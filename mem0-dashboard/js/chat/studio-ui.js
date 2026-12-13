// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio — the «Studio» page of the web chat (docs/brain-assist/SPEC.md
 * §17.7, §19.8): the place where people build and manage their agents,
 * separate from the gallery where they pick who to talk to.
 *
 *   Agenti            mine / of my shared accounts / published by others
 *   Catalogo          instruction templates and one list of the packaged
 *                     agents (ERI Chef…) and the configured hubs' agents:
 *                     Usa / Installa / Apri / Aggiornamento; hub items are
 *                     installed after a per-tool consent (§42.12,
 *                     js/chat/hub-ui.js); import a preset file
 *   Strumenti         tool sources: MCP and OpenAPI servers, their tools and
 *                     approvals, templates to add one («Integrato» when a
 *                     native integration covers it), «Create agent»
 *   Skill             ERI Skills (§42): text-only guidance, on/off and mode per
 *                     person (js/chat/skills-ui.js), plus the hubs' skills
 *   deep link         /?studio=<agents|catalog|tools|skills>&focus=<id>
 *                     (js/settings-link.js) opens a tab on one item
 *   builder           full page: identity, instructions (templates + «help me
 *                     write it»), model, tools grouped by source with their
 *                     approval state, knowledge, starters, who can use it,
 *                     versions, duplicate, export — and a test chat on the
 *                     side that runs the UNSAVED agent (`agent_draft`).
 *
 * Every server string is escaped; secrets are write-only (never prefilled,
 * never returned). Permissions are the server's: this page only hides what
 * the API would refuse. Pure logic: js/chat/studio.js (tests/studio.test.mjs).
 */
import { t, lang, d as fmtIn } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';
import { menuHtml } from './model-menu.js';
import { modelLocation } from './models.js';
import { assist as rawAssist, ChatSocket } from './client.js';
import { agentForm, agentBody, serviceRows, publishReport, agentGlyph, cssColor, autonomyOptions, TOOLS_ALL, TOOLS_NONE, TOOLS_CUSTOM } from './agents.js';
import { TurnState, newTurnId } from './stream.js';
import { renderMarkdown } from './markdown.js';
import { TRANSPORTS, serverBody, toolReasonKey, sortTools } from './automation.js';
import * as SX from './studio.js';
import * as OA from './mcp-oauth-model.js';
import { workSpaces, spaceById } from '../space-state.js';
import * as skillsUi from './skills-ui.js';
import * as panels from './studio-panels.js';
import * as proposalsUi from './proposals-ui.js';
import * as rosterUi from './roster-ui.js';
import * as alarmUi from './studio-alarm.js';
import * as toolModesUi from './studio-toolmodes.js';
import * as notesUi from './studio-notes.js';
import * as triggersUi from './studio-triggers.js';
import * as boardUi from './studio-board.js';
import * as hubUi from './hub-ui.js';
import * as architectUi from './studio-architect.js';

const enc = encodeURIComponent;
// Studio panels (studio-panels.js): one registration per extra tab, each in its own module (SPEC §423)
panels.registerPanel(proposalsUi.panel);
panels.registerPanel(notesUi.panel);
panels.registerPanel(rosterUi.panel);
panels.registerPanel(triggersUi.panel);   // SPEC §428: only with `autonomy.triggers`
panels.registerPanel(architectUi.panel);   // SPEC §814: only when GET /v1/builder/status says so (owner, web or desktop login)
panels.registerPanel(boardUi.panel);       // SPEC §428: only with `autonomy.handoff_record`
// …and one per edit-screen section (SPEC §425: home, alarm clock and limits of an agent)
panels.registerSection(alarmUi.section);
panels.registerSection(toolModesUi.section);   // SPEC §891: allow / ask / deny per tool, only with `autonomy.tool_modes`
panels.registerSection(architectUi.section);   // SPEC §814: «Modify with Architect» inside an agent's edit screen
// the color input needs a value; the theme accent when it is a plain #rrggbb
const FALLBACK_COLOR = '#7c5cff';
let ctx = null;        // {me(), agents(), reloadAgents(), errorText(e), startChat(id), sideButton(), assist?, spaceId?}
// The chat's transport (SPEC §131): a work conversation's space goes along.
const assist = (path, opts) => ((ctx && ctx.assist) || rawAssist)(path, opts);
let host = null;       // the .chat-page element
let root = null;       // our wrapper inside it (listeners live here)

const ST = {
  sub: 'agents',       // agents | presets | sources | skills
  page: 'list',        // list | builder | source | add
  focus: null,         // Deep link focus: id or key to scroll to after render
  mcp: null,           // GET /v1/mcp (can_manage, approvals_available…)
  servers: null,
  srcTpl: null,        // GET /v1/mcp/templates
  agentTpl: null,      // GET /v1/agents/templates
  catalogue: null,     // GET /v1/agents/tools
  integrations: [],    // GET /v1/integrations
  builder: null,       // {agent, base, selected, mode, prevInstr, busy}
  source: null,        // {server, tools}
  add: null,           // {tpl, probe}
  trash: null,         // GET /v1/agents/trash (SPEC §186.3)
  backup: null,        // GET /v1/agents/backup (SPEC §186.5)
};
// the builder's test chat (one at a time)
const T = { sock: null, conv: null, msgs: [], turn: null, note: '' };

const fail = e => toast(ctx ? ctx.errorText(e) : String(e?.message || e));
const badge = (text, tone) => `<span class="chat-auto-badge" data-tone="${escHtml(tone || 'idle')}">${escHtml(text)}</span>`;
const note = (text, tone) => `<p class="chat-auto-note" data-tone="${escHtml(tone || 'warn')}">${escHtml(text)}</p>`;
const when = v => { try { return fmtIn(new Date(v * 1000)); } catch { return ''; } };

// ── mounting ────────────────────────────────────────────────────────────────

/** `c`: {me, agents, reloadAgents, errorText, startChat, sideButton}. */
export function configure(c) {
  ctx = c;
  architectUi.setReload(() => c.reloadAgents && c.reloadAgents());
  skillsUi.configure({ assist: c.assist, render: () => { if (alive() && ST.sub === 'skills' && ST.page === 'list') render(); }, errorText: e => c.errorText(e) });
  panels.configureAll({ assist: c.assist, render: () => { if (alive() && ST.page === 'list' && panels.isPanel(ST.sub)) render(); }, errorText: e => c.errorText(e),
    openConversation: id => { if (c.openConversation) c.openConversation(id); },
    openAgent: id => { const a = findAgent(id); if (a) openBuilder(a); },
    openPanel: id => show(id) });
  hubUi.configure({ assist: c.assist, render: () => { if (alive() && ST.page === 'list' && (ST.sub === 'presets' || ST.sub === 'skills')) render(); }, errorText: e => c.errorText(e), reloadAgents: () => c.reloadAgents && c.reloadAgents(), openAgent: id => { const a = findAgent(id); if (a) openBuilder(a); } });
}

export function mount(el) {
  host = el;
  if (!root || !root.isConnected || root.parentNode !== el) {
    el.innerHTML = '<div class="st"></div>';
    root = el.querySelector('.st');
    root.addEventListener('click', onClick);
    root.addEventListener('change', onChange);
    root.addEventListener('input', onInput);
    root.addEventListener('submit', onSubmit);
    root.addEventListener('keydown', onKey);
    root.addEventListener('toggle', onToggle, true);
  }
  render();
  loadBasics();
  document.addEventListener('visibilitychange', onVisible);
  if (sessionStorage.getItem(OA.RETURN_KEY)) { ST.sub = 'sources'; finishOauthReturn(); }
}

export function unmount() {
  document.removeEventListener('visibilitychange', onVisible);
  disposeTest();
  host = null; root = null;
}

/** Agents changed elsewhere (reload): redraw a list, never a form being edited. */
export function refresh() {
  if (alive() && (ST.page === 'list' || ST.page === 'source')) render();
}

/**
 * Opens a sub view (`agents`, `presets`, `sources`, `skills`).
 * @param {string} sub - Subview name
 * @param {string} focus - Optional id or key to focus after render
 */
export function show(sub, focus) {
  if (SX.SUBVIEWS.includes(sub) || panels.isPanel(sub)) ST.sub = sub;
  ST.focus = focus || null;
  skillsUi.reset();
  panels.resetAll();
  hubUi.reset();
  leaveBuilder();
  ST.page = 'list';
  if (root) render();
}

/**
 * The builder for a saved agent (`a`), a new one (`null`) or a pre-filled
 * new one (`{draft}`: a preset-shaped object, e.g. from «Create agent»).
 */
export async function openBuilder(a, { draft = null } = {}) {
  leaveBuilder();
  ST.page = 'builder';
  const src = a || draft || null;
  const form = agentForm(src);
  ST.builder = { agent: a || null, base: form, selected: form.tools.slice(), mode: form.toolsMode,
    prevInstr: null, busy: false, unmapped: (a && a.unmapped_tools) || [],
    sharedWith: form.sharedWith.slice(), household: new Set(), plan: null };
  if (root) render();
  const hadSections = panels.hasSections();
  try { await loadCatalogue(); await panels.setCapsAll((ST.catalogue && ST.catalogue.autonomy) || {}); } catch (e) { fail(e); }
  if (ST.builder && ST.builder.base.visibility !== 'private') loadShare();
  // SPEC §264: the autonomy selector offers `act` only once the server said so; SPEC §425: so do the sections
  if (root && ST.page === 'builder' && (((ST.catalogue && ST.catalogue.autonomy && ST.catalogue.autonomy.levels) || []).includes('act')
    || (!hadSections && panels.hasSections()))) render();
  else if (root && ST.page === 'builder') renderPicker();
}

function alive() { return !!(root && root.isConnected); }

// ── sharing dialog (SPEC §447) ──────────────────────────────────────────────

/** The share panel under «Visibility»: who (everyone / chosen people) and, per tool server the agent uses, its
 *  state and the action. Empty for «private», for a non-administrator and while the catalogue is off. */
function shareHtml(vis) {
  const b = ST.builder;
  const pl = b && b.plan;
  if (!b || !pl || vis === 'private') return '';
  const people = vis === 'people'
    ? `<div class="st-share-people"><strong>${escHtml(t('tab.chat.studio.share.who'))}</strong>`
      + (pl.people.length ? pl.people.map(u => { const on = (b.sharedWith || []).includes(u.id);
          return `<label class="chat-check"><input type="checkbox" data-st-c="share-person" data-id="${escHtml(u.id)}"${on ? ' checked' : ''}> ${escHtml(u.name)}</label>`; }).join('')
        : `<small class="chat-auto-dim">${escHtml(t('tab.chat.studio.share.nobody'))}</small>`)
      + ((pl.plan.not_members || []).length ? note(t('tab.chat.studio.share.rep.not_members', { items: pl.plan.not_members.join(', ') }), 'warn') : '') + '</div>'
    : '';
  const rowsHtml = serviceRows(pl.plan, Array.from(b.household || [])).map(r => {
    const what = t(`tab.chat.studio.share.state.${r.state}`);
    const actHtml = r.can_confirm
      ? `<label class="chat-check"><input type="checkbox" data-st-c="share-household" data-slug="${escHtml(r.slug)}"${r.action === 'confirmed' ? ' checked' : ''}> ${escHtml(t('tab.chat.studio.share.household_share'))}</label>`
      : `<small class="chat-auto-dim">${escHtml(t(`tab.chat.studio.share.act.${r.action}`))}</small>`;
    return `<li class="st-share-row"><code>${escHtml(r.slug)}</code> ${badge(what, r.state === 'admin_only' ? 'warn' : 'idle')} ${actHtml}</li>`;
  }).join('');
  return people + (rowsHtml ? `<div class="st-share-svc"><strong>${escHtml(t('tab.chat.studio.share.services'))}</strong><ul class="chat-auto-list">${rowsHtml}</ul></div>` : '');
}

/** Fetches the plan (administrator only: a 403 just hides the panel) and redraws the panel in place. */
async function loadShare() {
  const b = ST.builder;
  if (!b || !root) return;
  const vis = root.querySelector('select[name=visibility]')?.value || b.base.visibility;
  const box = () => root && root.querySelector('[data-st-share]');
  if (vis === 'private' || !(ST.catalogue && ST.catalogue.autonomy && ST.catalogue.autonomy.catalog)) { if (box()) box().innerHTML = ''; return; }
  try {
    const body = currentBody();
    b.plan = await assist('/v1/agents/share-plan', { body: { tools: Array.isArray(body.tools) ? body.tools : null,
      shared_with: vis === 'people' ? (b.sharedWith || []) : undefined } });
  } catch { b.plan = null; }
  if (alive() && ST.builder === b && box()) box().innerHTML = shareHtml(vis);
}

async function loadBasics() {
  const jobs = [];
  if (!ST.mcp) jobs.push(assist('/v1/mcp').then(d => { ST.mcp = d; }).catch(() => { ST.mcp = { enabled: false, can_manage: false }; }));
  if (!ST.agentTpl) jobs.push(assist(`/v1/agents/templates?lang=${enc(lang)}`).then(d => { ST.agentTpl = d; }).catch(() => { ST.agentTpl = { templates: [], presets: [] }; }));
  if (ST.sub === 'sources' || ST.page === 'source') jobs.push(loadSources());
  if (ST.sub === 'agents' && (!ST.trash || !ST.backup)) jobs.push(loadBackups());
  const had = jobs.length;
  jobs.push(loadCatalogue().then(c => panels.setCapsAll((c && c.autonomy) || {})).catch(() => {}));   // which extra tabs the server offers (feature flags)
  await Promise.all(jobs);
  if (ST.published === undefined) await reloadPublished();
  if (alive() && (had || ST.page === 'list')) render();
}

async function loadSources() {
  try {
    const [list, tpl, integ] = await Promise.all([
      assist('/v1/mcp/servers'),
      assist(`/v1/mcp/templates?lang=${enc(lang)}`),
      assist('/v1/integrations').catch(() => null)
    ]);
    ST.servers = list.servers || [];
    ST.srcTpl = tpl;
    ST.integrations = (integ && integ.items) || [];
  } catch (e) { fail(e); ST.servers = ST.servers || []; ST.srcTpl = ST.srcTpl || { templates: [], groups: [] }; }
}

async function loadBackups() {
  const [tr, bk] = await Promise.all([
    assist('/v1/agents/trash').catch(() => ({ results: [] })),
    assist('/v1/agents/backup').catch(() => null),
  ]);
  ST.trash = tr.results || [];
  ST.backup = bk;
}

async function loadCatalogue(force = false) {
  if (ST.catalogue && !force) return ST.catalogue;
  ST.catalogue = await assist('/v1/agents/tools');
  return ST.catalogue;
}

/** SPEC §444: the agents the administrator published (only when the server's catalogue says `catalog`). */
async function reloadPublished() {
  const on = !!(ST.catalogue && ST.catalogue.autonomy && ST.catalogue.autonomy.catalog);
  if (!on) { ST.published = null; return; }
  try { ST.published = (await assist('/v1/agents/catalog')).results || []; } catch { ST.published = null; }
}

async function reloadPresets() {
  try { ST.agentTpl = await assist(`/v1/agents/templates?lang=${enc(lang)}`); } catch (e) { fail(e); }
}

// ── rendering ───────────────────────────────────────────────────────────────

function render() {
  if (!alive()) return;
  if (ST.page === 'builder') { root.innerHTML = builderHtml(); afterBuilderRender(); return; }
  if (ST.page === 'source') { root.innerHTML = headHtml() + sourceHtml(); return; }
  if (ST.page === 'add') { root.innerHTML = headHtml() + addHtml(); root.querySelector('.st-add input:not([type=hidden])')?.focus(); return; }
  let body = '';
  // «Installa» on a hub item opens its consent screen in the tab it came from
  if (hubUi.hasCur() && (ST.sub === 'presets' || ST.sub === 'skills')) body = hubUi.consent();
  else if (ST.sub === 'agents') body = agentsHtml();
  else if (ST.sub === 'presets') body = presetsHtml();
  else if (ST.sub === 'skills') body = skillsUi.html() + hubUi.skillsHtml();
  else if (panels.isPanel(ST.sub)) body = panels.getPanel(ST.sub).html();
  else body = sourcesHtml();
  root.innerHTML = headHtml() + body;
  applyFocus();
}

function applyFocus() {
  if (!ST.focus || !root || ST.page !== 'list') return;
  const sel = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(ST.focus) : String(ST.focus).replace(/["\\]/g, '');
  const el = root.querySelector(`[data-focus="${sel}"]`);
  if (!el) return;
  ST.focus = null;
  el.classList.add('st-focus');
  try {
    el.scrollIntoView({ block: 'center' });
  } catch {
    // old browsers
  }
}

function headHtml() {
  const tab = (id, label) => `<button type="button" role="tab" class="st-tab${ST.sub === id ? ' active' : ''}"
      aria-selected="${ST.sub === id}" data-st-sub="${escHtml(id)}">${escHtml(label)}</button>`;
  return `<header class="chat-page-head st-head">` + ctx.sideButton() + `
      <h2>${escHtml(t('tab.chat.studio.title'))}</h2><span class="chat-grow"></span>
      <button type="button" class="btn chat-page-btn" data-st="import">${escHtml(t('tab.chat.studio.import'))}</button>
      ${ST.sub === 'agents' ? `<button type="button" class="btn chat-page-btn" data-st="export-all" title="${escHtml(t('tab.chat.studio.export_all_hint'))}">${escHtml(t('tab.chat.studio.export_all'))}</button>` : ''}
      <button type="button" class="btn btn--primary chat-page-btn" data-st="new">＋ ${escHtml(t('tab.chat.agents.new'))}</button>
    </header>
    <p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.studio.lead'))}</p>
    <nav class="st-tabs" role="tablist" aria-label="${escHtml(t('tab.chat.studio.title'))}">`
    + tab('agents', t('tab.chat.studio.sub.agents')) + tab('presets', t('tab.chat.studio.sub.presets'))
    + tab('sources', t('tab.chat.studio.sub.sources')) + tab('skills', t('tab.chat.studio.sub.skills'))
    + panels.visiblePanels().map(p => tab(p.id, t(p.labelKey) + (p.badge && p.badge() ? ` (${p.badge()})` : ''))).join('') + `</nav>
    <input type="file" accept="application/json,.json" class="st-file" hidden>`;
}

// ── agents ──────────────────────────────────────────────────────────────────

function agentScope(a) {
  if (a.visibility === 'everyone') return t('tab.chat.agents.public');
  if (a.shared) return t('tab.chat.shared_of', { owner: a.owner });
  return t('tab.chat.agents.private');
}

function agentCard(a) {
  const color = cssColor(a.color);
  const tools = a.tools === null || a.tools === undefined ? t('tab.chat.studio.tools_all_short')
    : t('tab.chat.studio.tools_n', { n: String(a.tools.length) });
  const acts = [`<button type="button" class="btn" data-st="chat" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.studio.chat'))}</button>`];
  if (a.editable) acts.push(`<button type="button" class="btn" data-st="edit" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.gallery.act_edit'))}</button>`);
  acts.push(`<button type="button" class="btn" data-st="dup" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.gallery.act_duplicate'))}</button>`);
  acts.push(`<button type="button" class="btn" data-st="export" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.studio.export'))}</button>`);
  return `<li class="st-agent" data-focus="${escHtml(a.id)}"${color ? ` style="--gal-color:${escHtml(color)}"` : ''}>
    <button type="button" class="st-agent-main" data-st="${a.editable ? 'edit' : 'chat'}" data-id="${escHtml(a.id)}">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(agentGlyph(a))}</span>
      <span class="st-agent-txt"><strong>${escHtml(a.name)}</strong>
        <small>${escHtml(a.description || agentScope(a))}</small>
        <small class="chat-auto-dim">${escHtml(agentScope(a))} · ${escHtml(tools)}${a.source === 'preset' ? ' · ' + escHtml(t('tab.chat.studio.from_preset')) : ''}</small></span>
    </button>
    <div class="chat-form-actions chat-auto-actions">` + acts.join('') + `</div></li>`;
}

function agentsHtml() {
  const g = SX.studioGroups(ctx.agents(), ctx.me()?.user_id);
  const sec = (title, list, emptyKey) => `<section class="chat-gal-sec"><h3>${escHtml(title)}</h3>`
    + (list.length ? '<ul class="st-agents">' + list.map(agentCard).join('') + '</ul>'
      : `<p class="chat-auto-empty">${escHtml(t(emptyKey))}</p>`) + '</section>';
  let html = sec(t('tab.chat.studio.mine'), g.mine, 'tab.chat.studio.mine_empty');
  if (g.shared.length) html += sec(t('tab.chat.studio.shared'), g.shared, 'tab.chat.studio.mine_empty');
  if (g.others.length) html += sec(t('tab.chat.studio.others'), g.others, 'tab.chat.studio.mine_empty');
  return html + backupHtml() + trashHtml();
}

// ── backups (SPEC §186) ─────────────────────────────────────────────────────

function backupHtml() {
  const b = ST.backup;
  let bodyHtml = `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.bk.hint'))}</p>`;
  if (b && b.nextcloud) {
    const lastHtml = b.last_at ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.studio.bk.last', { when: when(b.last_at) }))} · ${escHtml(t(`tab.chat.studio.bk.status.${b.last_status || 'ok'}`))}${b.last_path ? ' · ' + escHtml(b.last_path) : ''}</small>` : '';
    bodyHtml += `<form class="chat-form st-backup" data-st-form="backup">
      <label class="chat-check"><input type="checkbox" name="enabled"${b.enabled ? ' checked' : ''}> ${escHtml(t('tab.chat.studio.bk.auto'))}</label>
      <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.bk.auto_hint', { file: b.file }))}</small>
      <label>${escHtml(t('tab.chat.studio.bk.folder'))} <input name="folder" maxlength="300" value="${escHtml(b.folder || '')}"></label>
      <div class="chat-form-actions"><button type="submit" class="btn">${escHtml(t('tab.chat.studio.bk.save'))}</button>
        <button type="button" class="btn" data-st="backup-run">${escHtml(t('tab.chat.studio.bk.run'))}</button></div>
      ${lastHtml}</form>`;
  } else if (b) {
    bodyHtml += note(t('tab.chat.studio.bk.no_nc'), 'idle');
  }
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.bk.title'))}</h3>${bodyHtml}</section>`;
}

function trashHtml() {
  const list = ST.trash || [];
  if (!list.length) return '';
  const rowsHtml = list.map(r => `<li class="chat-auto-item"><div class="chat-auto-row">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(r.emoji || '✦')}</span>
      <strong>${escHtml(r.name)}</strong><span class="chat-grow"></span>
      <button type="button" class="btn" data-st="untrash" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.trash.restore'))}</button>
      <button type="button" class="btn" data-st="purge" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.trash.purge'))}</button></div>
      <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.trash.when', { when: when(r.deleted_at), purge: when(r.purge_at) }))}</small></li>`).join('');
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.trash.title'))}</h3>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.trash.hint', { days: '30' }))}</p>
    <ul class="chat-auto-list">${rowsHtml}</ul></section>`;
}

async function exportAll() {
  try { download(SX.bundleFileName(), await assist('/v1/agents/export')); } catch (e) { fail(e); }
}

async function saveBackup(form) {
  const fd = new FormData(form);
  try {
    ST.backup = await assist('/v1/agents/backup', { method: 'PUT',
      body: { enabled: !!fd.get('enabled'), folder: String(fd.get('folder') || '') } });
    toast(t('tab.chat.studio.bk.saved'));
  } catch (e) { fail(e); }
  render();
}

async function runBackup(btn) {
  btn.disabled = true;
  try {
    ST.backup = await assist('/v1/agents/backup/run', { method: 'POST' });
    toast(t('tab.chat.studio.bk.done', { path: ST.backup.last_path || '' }));
  } catch (e) { fail(e); }
  render();
}

async function untrash(id) {
  try {
    const a = await assist(`/v1/agents/trash/${enc(id)}/restore`, { method: 'POST' });
    toast(t('tab.chat.studio.trash.restored', { name: a.name }));
    await ctx.reloadAgents();
  } catch (e) { fail(e); }
  await loadBackups(); render();
}

async function purge(id) {
  const r = (ST.trash || []).find(x => x.id === id);
  if (!confirm(t('tab.chat.studio.trash.purge_confirm', { name: r ? r.name : '' }))) return;
  try { await assist(`/v1/agents/trash/${enc(id)}`, { method: 'DELETE' }); } catch (e) { fail(e); }
  await loadBackups(); render();
}

// ── templates and presets ───────────────────────────────────────────────────

function presetsHtml() {
  const d = ST.agentTpl;
  if (!d) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
  const tpls = (d.templates || []).filter(x => x.id !== 'server').map(x => `<li class="st-tile">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(x.emoji || '✦')}</span>
      <strong>${escHtml(x.name)}</strong><small>${escHtml(x.description || '')}</small>
      <button type="button" class="btn" data-st="from-template" data-id="${escHtml(x.id)}">${escHtml(t('tab.chat.studio.use_template'))}</button>
    </li>`).join('');

  hubUi.ensure();
  const rows = SX.catalogAgentRows(hubUi.data(), d.presets, ctx.agents());
  const presets = rows.map(r => {
    const missing = (r.missing || []).length
      ? `<small class="chat-auto-err">${escHtml(t('tab.chat.studio.needs_sources', { list: r.missing.join(', ') }))}</small>` : '';
    let actionBtn = '';
    if (r.action === 'install') {
      actionBtn = `<button type="button" class="btn btn--primary" data-st="install" data-id="${escHtml(r.presetId)}">${escHtml(t('tab.chat.studio.install'))}</button>`;
    } else if (r.action === 'review') {
      actionBtn = `<button type="button" class="btn btn--primary" data-hub="review" data-key="${escHtml(r.key)}">${escHtml(t('tab.chat.studio.install'))}</button>`;
    } else if (r.action === 'open' || r.action === 'update') {
      actionBtn = `<button type="button" class="btn" data-st="edit" data-id="${escHtml(r.installedId)}">${escHtml(t('tab.chat.studio.open'))}</button>`;
      if (r.action === 'update') actionBtn += `<button type="button" class="btn btn--primary" data-st="hub-update" data-id="${escHtml(r.installedId)}">${escHtml(t('tab.chat.studio.upd.btn'))}</button>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.update_hint'))}</small>`;
    }
    let badges = '';
    if (r.origin) badges += badge('Hub · ' + r.origin, 'idle');
    if (!r.verified) badges += ' ' + badge(t('tab.chat.hub.unverified'), 'warn');
    if (r.action === 'update') badges += ' ' + badge(t('tab.chat.studio.update_available'), 'warn');
    return `<li class="st-tile" data-focus="${escHtml(r.key)}">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(r.emoji || '✦')}</span>
      <strong>${escHtml(r.name)}</strong><small>${escHtml(r.description || '')}</small>
      <span>` + badges + `</span>` + missing + `
      <div class="chat-form-actions chat-auto-actions">` + actionBtn
      + ((r.missing || []).length ? `<button type="button" class="btn" data-st-sub="sources">${escHtml(t('tab.chat.studio.sub.sources'))}</button>` : '')
      + '</div></li>';
  }).join('');

  let out = publishedHtml() + `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.templates'))}</h3>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.templates_hint'))}</p>
      <ul class="st-tiles">` + tpls + `</ul></section>
    <section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.presets'))}</h3>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.presets_hint'))}</p>`;

  for (const err of hubUi.hubErrors()) {
    out += note(err, 'warn');
  }

  out += presets ? '<ul class="st-tiles">' + presets + '</ul>' : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.presets_empty'))}</p>`;
  out += '</section>';
  return out;
}

function svcLabel(r) {
  if (r.kind === 'server') return t('tab.chat.studio.pub.svc.server', { name: r.label });
  const labels = { mail: t('tab.chat.studio.pub.svc.mail'), calendar: t('tab.chat.studio.pub.svc.calendar'),
    tasks: t('tab.chat.studio.pub.svc.tasks'), contacts: t('tab.chat.studio.pub.svc.contacts'),
    browser: t('tab.chat.studio.pub.svc.browser') };
  return labels[r.id] || r.label;
}

/** SPEC §444: agents published by the administrator, each with the services it needs and which ones THIS person has. */
function publishedHtml() {
  const list = ST.published;
  if (!list) return '';
  const rows = list.map(a => {
    const need = (a.requires || []).map(r => `<small class="${r.ok ? 'chat-auto-dim' : 'chat-auto-err'}">${r.ok ? '✓' : '✗'} ${escHtml(svcLabel(r))}</small>`).join(' ');
    const missing = (a.requires || []).some(r => !r.ok);
    const btn = a.added
      ? `<button type="button" class="btn" data-st="cat-remove" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.studio.pub.remove'))}</button>`
      : `<button type="button" class="btn btn--primary" data-st="cat-add" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.studio.pub.add'))}</button>`;
    return `<li class="st-tile" data-focus="pub-${escHtml(a.id)}">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(a.emoji || '✦')}</span>
      <strong>${escHtml(a.name)}</strong><small>${escHtml(a.description || '')}</small>
      <span>${badge(t('tab.chat.studio.pub.origin'), 'idle')}</span>
      <span>` + need + `</span>
      ${missing ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.studio.pub.own_data'))}</small>` : ''}
      <div class="chat-form-actions chat-auto-actions">` + btn + `${(a.requires || []).some(r => !r.ok && r.kind === 'server') ? `<button type="button" class="btn" data-st-sub="sources">${escHtml(t('tab.chat.studio.sub.sources'))}</button>` : ''}</div></li>`;
  }).join('');
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.pub.title'))}</h3>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.pub.hint'))}</p>`
    + (rows ? '<ul class="st-tiles">' + rows + '</ul>' : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.pub.empty'))}</p>`) + '</section>';
}

// ── tool sources ────────────────────────────────────────────────────────────

function tplOf(id) { return ((ST.srcTpl && ST.srcTpl.templates) || []).find(x => x.id === id) || null; }

function sourceCard(s) {
  const st = SX.sourceState(s);
  const used = SX.agentsUsing(ctx.agents(), s.slug, s.type);
  const tp = tplOf(s.template);
  return `<li class="st-src" data-focus="${escHtml(s.slug || s.id)}">
    <button type="button" class="st-src-main" data-st="source" data-id="${escHtml(s.id)}">
      <span class="chat-gal-av" aria-hidden="true">${escHtml((tp && tp.emoji) || (s.type === 'openapi' ? '🧾' : '🔌'))}</span>
      <span class="st-agent-txt"><strong>${escHtml(s.name)}</strong>
        <span class="chat-auto-row">` + badge(t(`tab.chat.mcp.type.${s.type === 'openapi' ? 'openapi' : 'mcp'}`), 'idle')
        + badge(t(`tab.chat.studio.src.state.${st.key}`), st.tone)
        + (s.shared ? badge(t('tab.chat.mcp.shared', { owner: s.owner }), 'idle') : '') + `</span>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.mcp.count', { available: String(s.tools_available ?? 0), total: String(s.tools_count ?? 0) }))}
          · ${escHtml(s.offer_to_eri ? t('tab.chat.mcp.offered') : t('tab.chat.mcp.agents_only'))}
          · ${escHtml(t('tab.chat.studio.src.used_by', { n: String(used.length) }))}</small>
        ${s.last_error ? `<small class="chat-auto-err">${escHtml(s.last_error)}</small>` : ''}</span>
    </button></li>`;
}

function sourcesHtml() {
  if (!ST.servers || !ST.srcTpl) { loadSources().then(() => { if (alive() && ST.sub === 'sources' && ST.page === 'list') render(); }); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  const info = ST.mcp || {};
  const manage = !!info.can_manage;
  let html = `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.src.lead'))}</p>`;
  if (info.enabled === false) html += note(t('tab.chat.mcp.disabled'), 'err');
  if (manage && info.approvals_available === false) html += note(t('tab.chat.mcp.no_approvals'));
  if (manage && info.encryption_available === false) html += note(t('tab.chat.mcp.no_encryption'));
  if (!manage) html += note(t('tab.chat.mcp.read_only'), 'idle');
  html += `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.src.connected'))}</h3>`
    + (ST.servers.length ? '<ul class="st-srcs">' + ST.servers.map(sourceCard).join('') + '</ul>'
      : `<p class="chat-auto-empty">${escHtml(t('tab.chat.mcp.empty'))}</p>`) + '</section>';
  if (manage) {
    // already-added templates are the «Collegate» cards above: list only what can still be added
    for (const g of SX.groupTemplates(ST.srcTpl.templates.filter(x => !x.added), ST.srcTpl.groups)) {
      if (!g.items.length) continue;
      html += `<section class="chat-gal-sec"><h3>${escHtml(t(`tab.chat.studio.src.group.${g.group}`))}</h3><ul class="st-tiles">`
        + g.items.map(x => {
          const it = x.added ? null : SX.integratedFor(x.id, ST.integrations);
          const href = it && it.configure_at && typeof it.configure_at.web === 'string' && it.configure_at.web.startsWith('/') ? it.configure_at.web : '/?settings=collegamenti';
          const actionHtml = it
            ? badge(t('tab.chat.studio.src.integrated'), 'ok') + `<a class="btn" href="${escHtml(href)}">${escHtml(t('tab.chat.studio.src.configured_in_links'))} ›</a>`
            : `<button type="button" class="btn" data-st="add" data-id="${escHtml(x.id)}">${escHtml(t('tab.chat.studio.src.add'))}</button>`;
          return `<li class="st-tile" data-focus="${escHtml(x.id)}">
            <span class="chat-gal-av" aria-hidden="true">${escHtml(x.emoji)}</span>
            <strong>${escHtml(x.custom ? t(`tab.chat.studio.src.custom.${x.type}`) : x.name)}</strong>
            <small>${escHtml(x.description || '')}</small>
            <span class="chat-auto-row">` + badge(t(`tab.chat.mcp.type.${x.type === 'openapi' ? 'openapi' : 'mcp'}`), 'idle')
            + (x.added ? badge(t('tab.chat.studio.src.added'), 'ok') : '') + `</span>
            <div class="chat-form-actions">` + actionHtml + `</div>
          </li>`;
        }).join('') + '</ul></section>';
    }
  }
  return html;
}

function sourceHtml() {
  const s = ST.source && ST.source.server;
  if (!s) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
  const manage = !!(ST.mcp && ST.mcp.can_manage) && s.can_manage !== false;
  const st = SX.sourceState(s);
  const used = SX.agentsUsing(ctx.agents(), s.slug, s.type);
  let html = `<div class="chat-auto-row st-src-head">
      <button type="button" class="btn" data-st="back">← ${escHtml(t('tab.chat.studio.sub.sources'))}</button>
      <strong>${escHtml(s.name)}</strong><code class="chat-auto-mono">${escHtml(s.slug)}</code>`
    + badge(t(`tab.chat.studio.src.state.${st.key}`), st.tone)
    + (s.auth && s.auth.configured ? badge(t('tab.chat.mcp.auth_set'), 'ok') : '') + `</div>
    <div class="chat-auto-mono chat-auto-dim">${escHtml(s.url)}</div>
    ${s.last_error ? `<div class="chat-auto-err">${escHtml(s.last_error)}</div>` : ''}
    ` + oauthBlock(s, manage) + `
    <div class="chat-form-actions chat-auto-actions">
      <button type="button" class="btn btn--primary" data-st="make-agent" data-id="${escHtml(s.id)}">✦ ${escHtml(t('tab.chat.studio.src.make_agent'))}</button>`
    + (manage ? `<label class="chat-check"><input type="checkbox" data-st-c="src-enabled"${s.enabled ? ' checked' : ''}> ${escHtml(t('tab.chat.mcp.enabled'))}</label>
      <label class="chat-check"><input type="checkbox" data-st-c="src-offer"${s.offer_to_eri ? ' checked' : ''}> ${escHtml(t('tab.chat.mcp.f.offer'))}</label>
      <button type="button" class="btn" data-st="src-test">${escHtml(t('tab.chat.mcp.test'))}</button>
      <button type="button" class="btn" data-st="src-refresh">${escHtml(t('tab.chat.mcp.refresh'))}</button>
      <button type="button" class="btn btn--danger" data-st="src-del">${escHtml(t('tab.chat.delete'))}</button>` : '') + `
    </div>`;
  if (used.length) {
    html += `<div class="chat-auto-row"><span class="chat-auto-dim">${escHtml(t('tab.chat.studio.src.used_by_list'))}</span>`
      + used.map(a => `<button type="button" class="chat-agent-chip" data-st="${a.editable ? 'edit' : 'chat'}" data-id="${escHtml(a.id)}">`
        + `<span>${escHtml(agentGlyph(a))}</span><span>${escHtml(a.name)}</span></button>`).join('') + '</div>';
  }
  const tl = ST.source.tools;
  html += `<h3 class="st-h3">${escHtml(t('tab.chat.mcp.tools'))}</h3>`;
  if (!tl) return html + `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
  if (tl.error) html += note(t('tab.chat.mcp.probe_fail', { code: tl.error.code || '?', message: tl.error.message || '' }), 'err');
  const tools = tl.tools || [];
  if (!tools.length) html += `<p class="chat-auto-empty">${escHtml(t('tab.chat.mcp.no_tools'))}</p>`;
  html += '<ul class="chat-auto-list">' + tools.map(x => srcToolRow(x, manage)).join('') + '</ul>';
  return html;
}

/** The sign-in block of an OAuth source: state, account, expiry, Connect / Disconnect, client settings. */
function oauthBlock(s, manage) {
  const a = OA.authState(s);
  if (a.type !== 'oauth') return '';
  const o = s.oauth || {};
  const act = OA.oauthActions(s, manage);
  const exp = OA.expiresAt(s);
  let h = `<section class="st-oauth" aria-live="polite"><div class="chat-auto-row">`
    + badge(t(`tab.chat.mcp.oauth.state.${a.key}`), a.tone)
    + (o.account ? `<span>${escHtml(t('tab.chat.mcp.oauth.account', { account: o.account }))}</span>` : '')
    + (o.issuer_host ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.provider', { host: o.issuer_host }))}</small>` : '')
    + (exp && a.key === 'connected' ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.expires', { when: when(exp) }))}</small>` : '')
    + '</div>';
  if (a.key === 'needs_reauth') h += note(t('tab.chat.mcp.oauth.reauth_hint'), 'err');
  if (a.key === 'pending') h += note(t('tab.chat.mcp.oauth.pending_hint'), 'warn');
  if (ST.oauthNote && ST.oauthNote.sid === s.id) h += note(ST.oauthNote.text, ST.oauthNote.tone);
  if (act.connect) {
    h += `<div class="chat-form-actions chat-auto-actions">
      <button type="button" class="btn btn--primary" data-st="oauth-connect">${escHtml(t(`tab.chat.mcp.oauth.${act.connectKey}`))}</button>`
      + (act.disconnect ? `<button type="button" class="btn" data-st="oauth-disconnect">${escHtml(t('tab.chat.mcp.oauth.disconnect'))}</button>` : '')
      + `</div>`;
    h += `<details class="st-oauth-client"${ST.oauthNote && ST.oauthNote.sid === s.id && ST.oauthNote.open ? ' open' : ''}><summary>${escHtml(t('tab.chat.mcp.oauth.settings'))}</summary>
      <form class="chat-form" data-st-form="oauth-client" autocomplete="off">` + oauthFields(o)
      + (o.client_source === 'manual' ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.client_set'))}</small>` : '')
      + `<div class="chat-form-actions"><button class="btn">${escHtml(t('common.save'))}</button></div></form></details>`;
  }
  return h + '</section>';
}

function srcToolRow(x, manage) {
  const reason = toolReasonKey(x.reason);
  const risk = x.risk === 'read' ? badge(t('tab.chat.mcp.risk.read'), 'ok') : badge(t('tab.chat.mcp.risk.write'), 'warn');
  const ctl = manage ? `<div class="chat-form-actions chat-auto-actions">
      <label class="chat-check"><input type="checkbox" data-st-c="tool-enabled" data-tool="${escHtml(x.name)}"${x.enabled ? ' checked' : ''}>
        ${escHtml(t('tab.chat.studio.src.expose'))}</label>
      <label class="chat-check">${escHtml(t('tab.chat.mcp.risk.label'))}
        <select data-st-c="tool-risk" data-tool="${escHtml(x.name)}">
          <option value="read"${x.risk === 'read' ? ' selected' : ''}>${escHtml(t('tab.chat.mcp.risk.read'))}</option>
          <option value="write"${x.risk === 'write' ? ' selected' : ''}>${escHtml(t('tab.chat.mcp.risk.write'))}</option>
        </select></label>
      ${x.risk === 'write' ? `<label class="chat-check"><input type="checkbox" data-st-c="tool-approval" data-tool="${escHtml(x.name)}"${x.trusted ? '' : ' checked'}>
        ${escHtml(t('tab.chat.studio.ask_approval'))}</label>` : ''}
    </div>` : '';
  return `<li class="chat-auto-item">
    <div class="chat-auto-row"><strong>${escHtml(x.title || x.name)}</strong>
      <code class="chat-auto-mono">${escHtml(x.exposed_name || '')}</code>`
      + (x.method ? `<code class="chat-auto-mono chat-auto-dim">${escHtml(`${x.method} ${x.path || ''}`)}</code>` : '') + risk
      + (x.needs_approval && x.available ? badge(t('tab.chat.mcp.needs_approval'), 'idle') : '')
      + (reason ? badge(t(reason), 'warn') : '') + `</div>
    ${x.description ? `<div class="chat-auto-dim">${escHtml(x.description)}</div>` : ''}` + ctl + '</li>';
}

async function openSource(id, refresh = false) {
  leaveBuilder();
  ST.page = 'source';
  if (!ST.servers) await loadSources();
  const s = (ST.servers || []).find(x => x.id === id);
  if (!s) { ST.page = 'list'; render(); return; }
  ST.source = { server: s, tools: null };
  render();
  try {
    const tl = await assist(`/v1/mcp/servers/${enc(id)}/tools${refresh ? '?refresh=true' : ''}`);
    tl.tools = sortTools(tl.tools);
    if (ST.source && ST.source.server.id === id) ST.source.tools = tl;
  } catch (e) { fail(e); if (ST.source) ST.source.tools = { tools: [], error: { code: e.code, message: e.message } }; }
  if (refresh) { await loadSources(); if (ST.source) ST.source.server = (ST.servers || []).find(x => x.id === id) || ST.source.server; }
  if (alive() && ST.page === 'source') render();
}

async function patchSourceTool(name, fields) {
  const s = ST.source.server;
  const y = host ? host.scrollTop : 0;
  try {
    const upd = await assist(`/v1/mcp/servers/${enc(s.id)}/tools/${enc(name)}`, { method: 'PATCH', body: fields });
    ST.source.tools.tools = (ST.source.tools.tools || []).map(x => (x.name === name ? { ...x, ...upd } : x));
    ST.catalogue = null;
  } catch (e) { fail(e); }
  render();
  if (host) host.scrollTop = y;
}

/** «Connect»: the provider's consent page opens in a NEW tab (the tab is opened first, inside the click,
 * so a pop-up blocker lets it through); the provider sends that tab back to the dashboard, which
 * finishes the sign-in (js/mcp-oauth-return.js). This tab refreshes when it is shown again. */
async function oauthConnect() {
  const s = ST.source && ST.source.server;
  if (!s) return;
  let tab = null;
  try { tab = window.open('about:blank', '_blank'); if (tab) tab.opener = null; } catch { tab = null; }
  ST.oauthNote = { text: t('tab.chat.mcp.oauth.opening'), tone: 'idle', sid: s.id };
  render();
  try {
    const d = await assist(`/v1/mcp/servers/${enc(s.id)}/oauth/start`, { body: {} });
    if (tab) tab.location.href = d.url;
    else ST.oauthLink = d.url;
    ST.oauthNote = { text: t('tab.chat.mcp.oauth.opened'), tone: 'idle', sid: s.id };
    ST.oauthWait = s.id;
  } catch (e) {
    if (tab) tab.close();
    const key = OA.errorKey(e && e.code);
    ST.oauthNote = { text: key ? t(key) : ctx.errorText(e), tone: 'err', sid: s.id, open: !!(e && e.code === 'mcp_oauth.client_required') };
  }
  render();
  if (ST.oauthLink && alive()) {
    const box = root.querySelector('.st-oauth');
    if (box) box.insertAdjacentHTML('beforeend', `<p><a class="btn" href="${escHtml(ST.oauthLink)}" target="_blank" rel="noopener noreferrer">${escHtml(t('tab.chat.mcp.oauth.open_link'))}</a></p>`);
    ST.oauthLink = null;
  }
}

async function saveOauthClient(form) {
  const s = ST.source && ST.source.server;
  if (!s) return;
  const f = new FormData(form);
  const body = { oauth: OA.oauthPatch({ scopes: f.get('oauth_scopes'), client_id: f.get('oauth_client_id'), client_secret: f.get('oauth_client_secret') }, s) };
  try {
    ST.source.server = await assist(`/v1/mcp/servers/${enc(s.id)}`, { method: 'PATCH', body });
    ST.servers = (ST.servers || []).map(x => (x.id === s.id ? ST.source.server : x));
    ST.oauthNote = { text: t('tab.chat.mcp.saved'), tone: 'ok', sid: s.id };
  } catch (e) { fail(e); }
  render();
}

/** Back from the provider: spend the stored return, with this person's session, then show the source. */
async function finishOauthReturn() {
  let ret = null;
  try { ret = JSON.parse(sessionStorage.getItem(OA.RETURN_KEY) || 'null'); sessionStorage.removeItem(OA.RETURN_KEY); } catch { ret = null; }
  if (!ret || !ret.state) return;
  try {
    const d = await assist('/v1/mcp/oauth/callback', { body: OA.callbackBody(ret) });
    toast(t('tab.chat.mcp.oauth.done'));
    await loadSources();
    if (d && d.server_id) { ST.oauthNote = { text: t('tab.chat.mcp.oauth.done'), tone: 'ok', sid: d.server_id }; openSource(d.server_id, true); }
  } catch (e) {
    const key = OA.errorKey(e && e.code);
    toast(key ? t(key) : ctx.errorText(e));
  }
}

/** The sign-in happened in another tab: when this one is shown again, read the new state. */
function onVisible() {
  if (document.visibilityState !== 'visible' || !alive() || !ST.oauthWait) return;
  const id = ST.oauthWait;
  loadSources().then(() => {
    const s = (ST.servers || []).find(x => x.id === id);
    if (s && s.oauth && s.oauth.status === 'connected') {
      ST.oauthWait = null; ST.oauthNote = { text: t('tab.chat.mcp.oauth.done'), tone: 'ok', sid: id };
      if (ST.page === 'source' && ST.source && ST.source.server.id === id) openSource(id, true);
    }
    if (alive()) render();
  });
}

async function patchSource(fields) {
  const s = ST.source.server;
  try {
    ST.source.server = await assist(`/v1/mcp/servers/${enc(s.id)}`, { method: 'PATCH', body: fields });
    ST.servers = (ST.servers || []).map(x => (x.id === s.id ? ST.source.server : x));
    ST.catalogue = null;
  } catch (e) { fail(e); }
  render();
}

/** «Create agent from this server»: the packaged preset (installed once) or a pre-filled builder. */
async function makeAgent(sid) {
  try {
    const d = await assist(`/v1/mcp/servers/${enc(sid)}/agent-draft?lang=${enc(lang)}`);
    if (d.preset) {
      await reloadPresets();
      const p = ((ST.agentTpl && ST.agentTpl.presets) || []).find(x => x.id === d.preset);
      if (p && p.installed_id) { await ctx.reloadAgents(); openBuilder(findAgent(p.installed_id)); return; }
      const a = await assist(`/v1/agents/presets/${enc(d.preset)}/install`, { body: { lang } });
      await ctx.reloadAgents(); ST.catalogue = null;
      toast(t('tab.chat.studio.installed', { name: a.name }));
      openBuilder(findAgent(a.id) || a);
      return;
    }
    openBuilder(null, { draft: d.agent });
  } catch (e) { fail(e); }
}

// ── add a source (template or manual) ───────────────────────────────────────

function ownerSelect(name = 'owner') {
  const owners = SX.ownerChoices(ctx.me());
  if (owners.length < 2) return '';
  return `<label class="chat-field"><span>${escHtml(t('tab.chat.studio.owner'))}</span><select name="${escHtml(name)}">`
    + owners.map(o => `<option value="${escHtml(o)}">${escHtml(o)}</option>`).join('') + '</select></label>';
}

/** The optional OAuth settings: scopes, and a client only for a provider that cannot register one itself. */
function oauthFields(cur) {
  return `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.oauth.scopes'))}</span>
      <input name="oauth_scopes" maxlength="1000" value="${escHtml((cur.scopes || []).join(' '))}" placeholder="${escHtml(t('tab.chat.mcp.oauth.scopes_hint'))}"></label>
    <div class="chat-auto-grid">
      <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.oauth.client_id'))}</span>
        <input name="oauth_client_id" maxlength="512" autocomplete="off"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.oauth.client_secret'))}</span>
        <input name="oauth_client_secret" type="password" maxlength="2048" autocomplete="new-password"></label>
    </div><small class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.client_hint'))}</small>`
    + (ST.mcp && ST.mcp.oauth_redirect_uri
      ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.redirect_uri'))} <code class="chat-auto-mono">${escHtml(ST.mcp.oauth_redirect_uri)}</code></p>` : '');
}

function addHtml() {
  const tp = ST.add && ST.add.tpl;
  if (!tp) return '';
  const head = `<div class="chat-auto-row"><button type="button" class="btn" data-st="back">← ${escHtml(t('tab.chat.studio.sub.sources'))}</button>
    <span class="chat-gal-av" aria-hidden="true">${escHtml(tp.emoji)}</span>
    <strong>${escHtml(tp.custom ? t(`tab.chat.studio.src.custom.${tp.type}`) : tp.name)}</strong></div>
    <p class="chat-auto-dim">${escHtml(tp.description || '')}</p>`;
  let fields = '';
  if (tp.custom) {
    const transports = TRANSPORTS.map(x => `<option value="${escHtml(x)}">${escHtml(t(`tab.chat.mcp.transport.${x}`))}</option>`).join('');
    fields = `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.name'))}</span><input name="name" maxlength="60" required></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.url'))}</span>
        <input name="url" type="url" maxlength="2048" required placeholder="${escHtml(t(tp.type === 'openapi' ? 'tab.chat.mcp.f.url_hint_openapi' : 'tab.chat.mcp.f.url_hint'))}"></label>`
      + (tp.type === 'openapi'
        ? `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.spec_url'))}</span>
            <input name="spec_url" maxlength="2048" placeholder="${escHtml(t('tab.chat.mcp.f.spec_url_hint'))}"></label>`
        : `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.transport'))}</span><select name="transport">` + transports + '</select></label>') + `
      ${tp.type === 'mcp' ? `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.oauth.auth_type'))}</span>
        <select name="auth_type" data-st-c="auth-type">`
        + OA.AUTH_TYPES.map(x => `<option value="${x}">${escHtml(t(`tab.chat.mcp.oauth.type.${x}`))}</option>`).join('')
        + '</select></label>' : ''}
      <div class="chat-auto-grid" data-auth-block="header">
        <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.header'))}</span><input name="header" maxlength="64" value="Authorization"></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.secret'))}</span>
          <input name="secret" type="password" maxlength="4096" autocomplete="new-password" placeholder="${escHtml(t('tab.chat.mcp.f.secret_hint'))}"></label>
      </div>
      <div data-auth-block="oauth" hidden>
        <p class="chat-auto-dim">${escHtml(t('tab.chat.mcp.oauth.add_hint'))}</p>` + oauthFields({}) + `
      </div>
      <label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.timeout'))}</span><input name="timeout_s" type="number" min="2" max="120" value="15"></label>`;
  } else {
    fields = `<label class="chat-field"><span>${escHtml(t('tab.chat.mcp.f.name'))}</span>
      <input name="name" maxlength="60" required value="${escHtml(tp.name)}"></label>`
      + (tp.url ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.src.fixed_url'))} <code class="chat-auto-mono">${escHtml(tp.url)}</code></p>` : '')
      + tp.fields.map(f => `<label class="chat-field"><span>${escHtml(f.label)}${f.required ? ' *' : ''}</span>
          <input name="f_${escHtml(f.key)}" ${f.kind === 'secret' ? 'type="password" autocomplete="new-password"' : f.kind === 'url' ? 'type="url"' : ''}
            maxlength="${f.kind === 'secret' ? '4096' : '2048'}" placeholder="${escHtml(f.placeholder || '')}"
            value="${escHtml(f.kind === 'secret' ? '' : f.default || '')}"${f.required && !f.default ? ' required' : ''}>
          ${f.help ? `<small class="chat-auto-dim">${escHtml(f.help)}</small>` : ''}</label>`).join('');
    if (tp.fields.some(f => f.kind === 'secret')) fields += `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.src.secret_note'))}</p>`;
    if (tp.auth_type === 'oauth') fields += `<p class="chat-auto-note" data-tone="idle">${escHtml(t('tab.chat.mcp.oauth.add_hint'))}</p>`;
  }
  const probe = ST.add.probe;
  return head + `<form class="chat-form st-add" data-st-form="add" autocomplete="off">` + fields + ownerSelect() + `
      <label class="chat-check"><input type="checkbox" name="offer_to_eri"${tp.offer_to_eri ? ' checked' : ''}> ${escHtml(t('tab.chat.mcp.f.offer'))}</label>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.src.offer_hint'))}</p>
      <div class="chat-auto-probe" aria-live="polite">` + (probe ? probeHtml(probe) : '') + `</div>
      <div class="chat-form-actions">
        <button type="button" class="btn" data-st="back">${escHtml(t('common.cancel'))}</button>
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-st="probe">${escHtml(t('tab.chat.studio.src.test_discover'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div></form>`;
}

function probeHtml(r) {
  if (r.testing) return `<p class="chat-auto-dim">${escHtml(t('tab.chat.mcp.testing'))}</p>`;
  if (r.errorText) return note(r.errorText, 'err');
  if (!r.ok) return note(t('tab.chat.mcp.probe_fail', { code: r.error?.code || '?', message: r.error?.message || '' }), 'err');
  const list = (r.tools || []).slice(0, 40).map(x => `<li><code class="chat-auto-mono">${escHtml(x.name)}</code>
      <span class="chat-auto-dim">${escHtml(x.description || '')}</span></li>`).join('');
  return note(t('tab.chat.mcp.probe_ok', { name: r.server_info?.name || '?', transport: r.transport || '?',
    count: String(r.tools_count ?? 0), ms: String(r.ms ?? 0) }), 'ok')
    + (list ? '<ul class="st-probe-tools">' + list + '</ul>' : '');
}

function addValues() {
  const f = new FormData(root.querySelector('form[data-st-form="add"]'));
  const tp = ST.add.tpl;
  if (tp.custom) {
    const raw = { type: tp.type, name: f.get('name'), url: f.get('url'), spec_url: f.get('spec_url'),
      transport: f.get('transport'), header: f.get('header'), secret: f.get('secret'), timeout_s: f.get('timeout_s'),
      offer_to_eri: f.get('offer_to_eri') === 'on',
      auth_type: f.get('auth_type') || 'header', scopes: f.get('oauth_scopes'),
      client_id: f.get('oauth_client_id'), client_secret: f.get('oauth_client_secret') };
    return { custom: true, raw, body: serverBody(raw), owner: f.get('owner') };
  }
  const raw = {};
  for (const x of tp.fields) raw[x.key] = f.get('f_' + x.key);
  const { values, missing } = SX.templateValues(tp, raw);
  return { custom: false, values, missing, name: String(f.get('name') || '').trim(), owner: f.get('owner'),
    offer: f.get('offer_to_eri') === 'on' };
}

async function probeAdd() {
  const v = addValues();
  if (!v.custom && v.missing.length) { toast(t('tab.chat.studio.src.missing', { list: v.missing.join(', ') })); return; }
  ST.add.probe = { testing: true };
  root.querySelector('.chat-auto-probe').innerHTML = probeHtml(ST.add.probe);
  try {
    ST.add.probe = v.custom
      ? await assist('/v1/mcp/test', { body: serverBody(v.raw, { forTest: true }) })
      : await assist(`/v1/mcp/templates/${enc(ST.add.tpl.id)}/test`, { body: { values: v.values } });
  } catch (e) { ST.add.probe = { errorText: ctx.errorText(e) }; }
  const box = root.querySelector('.chat-auto-probe');
  if (box) box.innerHTML = probeHtml(ST.add.probe);
}

async function saveAdd() {
  const v = addValues();
  let saved;
  try {
    if (v.custom) {
      const body = { ...v.body };
      if (v.owner) body.owner = String(v.owner);
      saved = await assist('/v1/mcp/servers', { body });
    } else {
      if (v.missing.length) { toast(t('tab.chat.studio.src.missing', { list: v.missing.join(', ') })); return; }
      const body = { values: v.values, offer_to_eri: v.offer };
      if (v.name) body.name = v.name;
      if (v.owner) body.owner = String(v.owner);
      saved = await assist(`/v1/mcp/templates/${enc(ST.add.tpl.id)}`, { body });
    }
  } catch (e) { fail(e); return; }
  toast(t('tab.chat.mcp.saved'));
  ST.add = null; ST.catalogue = null;
  await loadSources();
  openSource(saved.id);
}

// ── builder ─────────────────────────────────────────────────────────────────

function findAgent(id) { return (ctx.agents() || []).find(a => a.id === id) || null; }

function builderHtml() {
  const b = ST.builder;
  const a = b.agent;
  const f = b.base;
  const editable = !a || a.editable;
  const tpl = (ST.agentTpl && ST.agentTpl.templates) || [];
  const models = (ST.catalogue && ST.catalogue.models) || [];
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  // SPEC §197: the model's own name and a coloured tag of where it runs (the same menu as the chat's)
  const modelMenu = menuHtml({
    attr: 'agent-model', inputName: 'model', current: f.model || '', down: true, label: t('tab.chat.agents.model'), t, escHtml,
    options: [{ key: '', label: t('tab.chat.agents.model_default'), location: null, available: true }]
      .concat(models.map(m => ({ key: m.id, label: m.label || m.id, location: modelLocation(m.cloud === true, m.paid === true), available: true })))
      .concat(f.model && !models.some(m => m.id === f.model) ? [{ key: f.model, label: f.model, location: null, available: true }] : []),
  });
  const mode = (v, label) => `<label class="chat-check"><input type="radio" name="toolsMode" value="${escHtml(v)}"${b.mode === v ? ' checked' : ''}> ${escHtml(label)}</label>`;
  const title = a ? (editable ? t('tab.chat.agents.edit') : a.name) : t('tab.chat.agents.new');
  const owner = !a ? ownerSelect() : `<p class="chat-auto-dim">${escHtml(agentScopeLine(a))}</p>` + spaceBlock(a);
  const unmapped = (b.unmapped || []).length
    ? `<p class="chat-auto-note">${escHtml(t('tab.chat.agents.unmapped', { list: b.unmapped.join(', ') }))}</p>` : '';
  return `<header class="chat-page-head st-head">` + ctx.sideButton() + `
      <button type="button" class="btn" data-st="back">← ${escHtml(t('tab.chat.studio.title'))}</button>
      <h2>${escHtml(title)}</h2><span class="chat-grow"></span>
      <button type="button" class="btn st-test-toggle" data-st="test-toggle">${escHtml(t('tab.chat.studio.test.title'))}</button>
    </header>
    <div class="st-builder">
    <form class="chat-form st-form" data-st-form="agent" autocomplete="off">
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.studio.b.identity'))}</legend>
        <div class="st-row">
          <label class="chat-field"><span>${escHtml(t('tab.chat.agents.emoji'))}</span>
            <input name="emoji" maxlength="8" size="3" value="${escHtml(f.emoji)}"></label>
          <label class="chat-field"><span>${escHtml(t('tab.chat.project.color'))}</span>
            <input type="color" name="color" value="${escHtml(f.color || cssColor(accent) || FALLBACK_COLOR)}"></label>
          <label class="chat-field chat-grow"><span>${escHtml(t('tab.chat.project.name'))}</span>
            <input name="name" maxlength="80" required value="${escHtml(f.name)}"></label>
        </div>
        <label class="chat-field"><span>${escHtml(t('tab.chat.project.description'))}</span>
          <input name="description" maxlength="500" value="${escHtml(f.description)}"></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.studio.b.summary'))}</span>
          <input name="summary" maxlength="240" value="${escHtml(f.summary || '')}">
          <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.summary_hint'))}</small></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.studio.b.keywords'))}</span>
          <input name="keywords" maxlength="1200" value="${escHtml(f.keywords || '')}">
          <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.keywords_hint'))}</small></label>
        ${a && editable && (a.languages || []).length > 1 ? `<label class="chat-field"><span>${escHtml(t('tab.chat.studio.b.lang'))}</span>
          <select data-st-c="agent-lang">${a.languages.map(l => `<option value="${escHtml(l)}"${l === a.lang ? ' selected' : ''}>${escHtml(langName(l))}</option>`).join('')}</select>
          <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.lang_hint'))}</small></label>` : ''}
      </fieldset>
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.project.instructions'))}</legend>
        <div class="st-row st-row--wrap">
          <label class="chat-field chat-grow"><span>${escHtml(t('tab.chat.studio.b.template'))}</span>
            <select data-st-c="template"><option value="">${escHtml(t('tab.chat.studio.b.template_pick'))}</option>`
            + tpl.map(x => `<option value="${escHtml(x.id)}">${escHtml(`${x.emoji} ${x.name}`)}</option>`).join('') + `</select></label>
          <button type="button" class="btn" data-st="write"${b.busy ? ' disabled' : ''}>✨ ${escHtml(t(b.busy ? 'tab.chat.studio.b.writing' : 'tab.chat.studio.b.write'))}</button>
          ${b.prevInstr !== null ? `<button type="button" class="btn" data-st="write-undo">${escHtml(t('tab.chat.studio.b.write_undo'))}</button>` : ''}
        </div>
        <label class="chat-field"><span class="st-sr">${escHtml(t('tab.chat.project.instructions'))}</span>
          <textarea name="instructions" rows="12" maxlength="8000"
            placeholder="${escHtml(t('tab.chat.agents.instructions_hint'))}">${escHtml(f.instructions)}</textarea></label>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.write_hint'))}</small>
      </fieldset>
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.agents.model'))}</legend>
        ` + modelMenu + `
      </fieldset>
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.agents.tools'))}</legend>
        <div class="chat-seg-row">` + mode(TOOLS_ALL, t('tab.chat.agents.tools_all'))
          + mode(TOOLS_NONE, t('tab.chat.agents.tools_none')) + mode(TOOLS_CUSTOM, t('tab.chat.agents.tools_custom')) + `</div>
        <div class="st-picker"${b.mode === TOOLS_CUSTOM ? '' : ' hidden'}></div>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.agents.tools_hint'))}</small>` + unmapped + `
        <button type="button" class="btn st-link" data-st-sub-go="sources">${escHtml(t('tab.chat.studio.b.add_source'))}</button>
      </fieldset>
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.studio.b.knowledge'))}</legend>
        <label class="chat-field"><span>${escHtml(t('tab.chat.agents.knowledge'))}</span>
          <textarea name="knowledge" rows="3" placeholder="${escHtml(t('tab.chat.agents.knowledge_hint'))}">${escHtml(f.knowledge)}</textarea></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.agents.starters'))}</span>
          <textarea name="starters" rows="4" placeholder="${escHtml(t('tab.chat.agents.starters_hint'))}">${escHtml(f.starters)}</textarea></label>
      </fieldset>
      <fieldset class="st-card"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.agents.visibility'))}</legend>` + owner + `
        <select name="visibility">
          <option value="private"${f.visibility === 'private' ? ' selected' : ''}>${escHtml(t('tab.chat.studio.b.vis_private'))}</option>
          <option value="everyone"${f.visibility === 'everyone' ? ' selected' : ''}>${escHtml(t('tab.chat.agents.public'))}</option>
          <option value="people"${f.visibility === 'people' ? ' selected' : ''}>${escHtml(t('tab.chat.studio.share.people'))}</option>
        </select>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.vis_hint'))}</small>
        <div class="st-share" data-st-share>` + shareHtml(f.visibility) + `</div>
      </fieldset>
      ` + autonomyBlock(f, editable, a) + panels.sectionsHtml(a, editable) + `
      <div class="chat-form-actions st-actions">`
        + (a && a.deletable ? `<button type="button" class="btn btn--danger" data-st="delete">${escHtml(t('tab.chat.delete'))}</button>` : '')
        + (a && editable ? `<button type="button" class="btn" data-st="versions">${escHtml(t('tab.chat.studio.b.versions'))}</button>` : '')
        + `<button type="button" class="btn" data-st="export-form">${escHtml(t('tab.chat.studio.export'))}</button>`
        + (a ? `<button type="button" class="btn" data-st="dup" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.gallery.act_duplicate'))}</button>` : '') + `
        <span class="chat-grow"></span>
        ${a ? `<button type="button" class="btn" data-st="chat" data-id="${escHtml(a.id)}">${escHtml(t('tab.chat.studio.chat'))}</button>` : ''}
        ${editable ? `<button class="btn btn--primary">${escHtml(t('common.save'))}</button>` : ''}
      </div>
    </form>
    <aside class="st-test" aria-label="${escHtml(t('tab.chat.studio.test.title'))}">` + testHtml() + `</aside>
    </div>`;
}

/** SPEC §264: the autonomy selector (off | read | propose | act), the @alias and consult opt-ins, the monthly budget. */
function autonomyBlock(f, editable, a) {
  const offered = ((ST.catalogue && ST.catalogue.autonomy && ST.catalogue.autonomy.levels) || ['off', 'read', 'propose']);
  const levels = autonomyOptions(offered.includes('act'), f.autonomy);
  const opt = lv => `<label class="st-auto-opt${f.autonomy === lv ? ' is-on' : ''}">
      <input type="radio" name="autonomy" value="${escHtml(lv)}"${f.autonomy === lv ? ' checked' : ''}${lv === 'act' && !offered.includes('act') ? ' disabled' : ''}>
      <span class="st-auto-name">${escHtml(t(`tab.chat.studio.auto.${lv}`))}</span>
      <small>${escHtml(t(`tab.chat.studio.auto.${lv}_what`))}</small></label>`;
  return `<fieldset class="st-card st-auto"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.studio.auto.title'))}</legend>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.auto.intro'))}</p>
      <div class="st-auto-opts" role="radiogroup" aria-label="${escHtml(t('tab.chat.studio.auto.title'))}">` + levels.map(opt).join('') + `</div>
      <p class="chat-auto-note" data-st-auto-note${f.autonomy === 'off' ? ' hidden' : ''}>${escHtml(t('tab.chat.studio.auto.how'))}</p>
      <div class="st-row st-row--wrap">
        <label class="chat-field"><span>${escHtml(t('tab.chat.studio.auto.alias'))}</span>
          <input name="alias" maxlength="24" placeholder="finance" value="${escHtml(f.alias)}">
          <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.auto.alias_hint'))}</small></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.studio.auto.budget'))}</span>
          <input name="budget" inputmode="decimal" maxlength="9" value="${escHtml(f.budget)}">
          <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.auto.budget_hint'))}</small></label>
      </div>
      <label class="chat-check"><input type="checkbox" name="callable"${f.callable ? ' checked' : ''}> ${escHtml(t('tab.chat.studio.auto.callable'))}</label>
      <label class="chat-check"><input type="checkbox" name="canConsult"${f.canConsult ? ' checked' : ''}> ${escHtml(t('tab.chat.studio.auto.can_consult'))}</label>
      <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.auto.consult_hint'))}</small>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.auto.consult_per_turn'))}</span>
        <input name="consultPerTurn" type="number" min="1" max="10" inputmode="numeric" placeholder="1" value="${escHtml(f.consultPerTurn || '')}">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.auto.consult_per_turn_hint'))}</small></label>
      ` + (a ? `<div class="st-proposals" data-st-proposals data-id="${escHtml(a.id)}"></div>` : '') + `
    </fieldset>`;
}

/** SPEC §264: pending proposals of an agent, with Approve / Reject (the server checks who may decide). */
async function loadProposals() {
  const box = root && root.querySelector('[data-st-proposals]');
  if (!box) return;
  let rows = [];
  try { rows = (await assist(`/v1/agents/${enc(box.dataset.id)}/proposals`)).results || []; } catch (_) { return; }
  if (!rows.length) { box.innerHTML = ''; return; }
  box.innerHTML = `<h4>${escHtml(t('tab.chat.studio.auto.proposals'))}</h4>` + rows.map(r => `<div class="st-prop">
      <div><strong>${escHtml(r.label)}</strong><code>${escHtml(JSON.stringify(r.params))}</code></div>
      <div class="st-row"><button type="button" class="btn btn--primary" data-st="prop-approve" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.auto.approve'))}</button>
        <button type="button" class="btn" data-st="prop-reject" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.auto.reject'))}</button></div></div>`).join('');
}

/** SPEC §245: the work space an agent belongs to, or the copy-to-space control of a personal one. */
function spaceBlock(a) {
  if (a.space_id) {
    const sp = spaceById(a.space_id);
    return `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.space_bound', { name: (sp && sp.name) || '' }))}</p>`;
  }
  const ws = workSpaces();
  if (!ws.length || a.shared || !a.editable) return '';
  return `<div class="st-space-copy"><label class="chat-field"><span>${escHtml(t('tab.chat.studio.b.space_copy'))}</span>
      <select data-st-c="copyspace">` + ws.map(x => `<option value="${escHtml(x.id)}">${escHtml(x.name || x.id)}</option>`).join('') + `</select></label>
    <button type="button" class="btn" data-st="copy-space">${escHtml(t('tab.chat.studio.b.space_copy_go'))}</button>
    <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.space_copy_hint'))}</small></div>`;
}

function agentScopeLine(a) {
  const who = a.shared ? t('tab.chat.shared_of', { owner: a.owner }) : t('tab.chat.studio.owner_me');
  return t('tab.chat.studio.b.owned_by', { who });
}

function afterBuilderRender() {
  renderPicker(); loadProposals();
  const a = ST.builder && ST.builder.agent;
  panels.mountSections(root, a, !a || a.editable);       // SPEC §425: home, alarm clock and limits
}

/** The tool picker, grouped by source, re-rendered alone (the form keeps its values). */
function renderPicker() {
  const box = root && root.querySelector('.st-picker');
  if (!box) return;
  const b = ST.builder;
  if (!ST.catalogue) { box.innerHTML = `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; return; }
  const groups = SX.toolGroups(ST.catalogue.tools);
  const manage = !!(ST.mcp && ST.mcp.can_manage);
  const open = b.openGroups || (b.openGroups = new Set(['builtin']));
  let html = '';
  for (const g of groups) {
    const state = SX.groupState(g, b.selected);
    const label = g.kind === 'builtin' ? t('tab.chat.studio.b.g_builtin') : g.kind === 'device' ? t('tab.chat.studio.b.g_device') : g.server;
    const count = g.tools.filter(x => SX.isSelected(b.selected, x.name, g)).length;
    const unfold = open.has(g.key) || state === 'some';
    const ctl = g.kind === 'server'
      ? `<div class="chat-seg st-mode" role="group" aria-label="${escHtml(t('tab.chat.studio.b.g_mode', { name: g.server }))}">`
        + [['all', t('tab.chat.studio.b.mode_all')], ['some', t('tab.chat.studio.b.mode_some')], ['none', t('tab.chat.studio.b.mode_none')]].map(([m, lbl]) => `<button type="button" class="chat-seg-btn${state === m ? ' active' : ''}" data-st="group-mode"
            data-key="${escHtml(g.key)}" data-mode="${escHtml(m)}" aria-pressed="${state === m ? 'true' : 'false'}">${escHtml(lbl)}</button>`).join('') + '</div>'
      : '';
    html += `<div class="st-group" data-key="${escHtml(g.key)}"><div class="st-group-head">`
      + (g.kind === 'server'
        ? `<strong>${escHtml(label)}</strong>`
        : `<label class="chat-check" title="${escHtml(t('tab.chat.studio.b.g_all'))}">
          <input type="checkbox" data-st-c="group" data-key="${escHtml(g.key)}"${state === 'all' ? ' checked' : ''} data-mixed="${state === 'some' ? '1' : ''}">
          <strong>${escHtml(label)}</strong></label>`)
      + ctl
      + (g.kind === 'server' ? badge(t(`tab.chat.mcp.type.${g.protocol === 'openapi' ? 'openapi' : 'mcp'}`), 'idle') : '')
      + (g.pattern && state === 'all' ? `<code class="chat-auto-mono chat-auto-dim">${escHtml(g.pattern)}</code>` : '') + `</div>
      <details data-key="${escHtml(g.key)}"${unfold ? ' open' : ''}>
        <summary>${escHtml(t('tab.chat.studio.b.g_tools', { n: String(count), total: String(g.tools.length) }))}</summary>
        <div class="st-tools">` + g.tools.map(x => toolRow(x, g, manage)).join('') + '</div></details></div>';
  }
  const extra = SX.extraSelected(b.selected, groups);
  if (extra.length) {
    html += `<div class="st-extra"><span class="chat-auto-dim">${escHtml(t('tab.chat.studio.b.extra'))}</span>`
      + extra.map(n => `<span class="pf-chip"><code>${escHtml(n)}</code>
          <button type="button" class="chat-icon" data-st="drop-tool" data-name="${escHtml(n)}" aria-label="${escHtml(t('tab.chat.delete'))}">✕</button></span>`).join('') + '</div>';
  }
  box.innerHTML = html;
  box.querySelectorAll('input[data-mixed="1"]').forEach(i => { i.indeterminate = true; });
}

function toolRow(x, g, manage) {
  const on = SX.isSelected(ST.builder.selected, x.name, g);
  let extra = '';
  if (x.kind === 'mcp') {
    extra += x.risk === 'read' ? badge(t('tab.chat.mcp.risk.read'), 'ok') : badge(t('tab.chat.mcp.risk.write'), 'warn');
    if (x.risk === 'write') {
      extra += manage
        ? `<label class="chat-check st-approval" title="${escHtml(t('tab.chat.studio.b.approval_hint'))}"><input type="checkbox" data-st-c="approval"
            data-sid="${escHtml(x.server_id || '')}" data-tool="${escHtml(x.tool || '')}"${x.trusted ? '' : ' checked'}> ${escHtml(t('tab.chat.studio.ask_approval'))}</label>`
        : badge(t(x.trusted ? 'tab.chat.studio.b.trusted' : 'tab.chat.mcp.needs_approval'), x.trusted ? 'warn' : 'idle');
    }
  }
  return `<div class="st-tool"><label class="chat-check" title="${escHtml(x.description || x.name)}">
      <input type="checkbox" data-st-c="tool" data-name="${escHtml(x.name)}" data-key="${escHtml(g.key)}"${on ? ' checked' : ''}>
      <code>${escHtml(x.kind === 'mcp' ? (x.tool || x.name) : x.name.replace(/^device:/, ''))}</code>
      <small>${escHtml(x.description || '')}</small></label>` + extra + '</div>';
}

function groupByKey(key) {
  return SX.toolGroups((ST.catalogue && ST.catalogue.tools) || []).find(g => g.key === key) || null;
}

/** The builder's current API body (agentBody of the form + the picker's selection). */
function currentBody() {
  const form = root.querySelector('form[data-st-form="agent"]');
  const fd = new FormData(form);
  const b = ST.builder;
  return agentBody({
    name: fd.get('name') ?? b.base.name, description: fd.get('description') ?? b.base.description,
    summary: fd.get('summary') ?? b.base.summary,
    keywords: fd.get('keywords') ?? b.base.keywords,
    emoji: fd.get('emoji') ?? b.base.emoji, color: fd.get('color') ?? b.base.color,
    instructions: form.querySelector('[name=instructions]')?.value ?? b.base.instructions,
    model: fd.get('model') ?? b.base.model, toolsMode: b.mode, tools: b.selected,
    starters: fd.get('starters') ?? b.base.starters, knowledge: fd.get('knowledge') ?? b.base.knowledge,
    visibility: fd.get('visibility') ?? b.base.visibility,
    sharedWith: b.sharedWith || [], shareHousehold: Array.from(b.household || []),
    autonomy: fd.get('autonomy') ?? b.base.autonomy, alias: fd.get('alias') ?? b.base.alias,
    budget: fd.get('budget') ?? b.base.budget, callable: fd.get('callable') !== null ? true : false,
    canConsult: fd.get('canConsult') !== null,
    consultPerTurn: fd.get('consultPerTurn') ?? b.base.consultPerTurn,
  });
}

async function saveBuilder() {
  const b = ST.builder;
  const body = currentBody();
  if (!body.name) { toast(t('tab.chat.studio.b.name_required')); return; }
  const owner = root.querySelector('form[data-st-form="agent"] select[name=owner]')?.value;
  try {
    let saved;
    if (b.agent) saved = await assist(`/v1/agents/${enc(b.agent.id)}`, { method: 'PATCH', body });
    else saved = await assist('/v1/agents', { body: owner ? { ...body, owner } : body });
    toast(t('tab.chat.agents.saved'));
    for (const r of publishReport(saved.publish)) toast(t(`tab.chat.studio.share.rep.${r.key}`, { items: r.items.join(', ') }));
    await ctx.reloadAgents();
    const fresh = findAgent(saved.id) || saved;
    // keep the test chat: same agent, now saved
    b.agent = fresh; b.base = agentForm(fresh); b.selected = b.base.tools.slice(); b.mode = b.base.toolsMode;
    b.unmapped = fresh.unmapped_tools || [];
    render();
  } catch (e) { fail(e); }
}

function applyTemplate(id) {
  const tp = ((ST.agentTpl && ST.agentTpl.templates) || []).find(x => x.id === id);
  if (!tp) return;
  const form = root.querySelector('form[data-st-form="agent"]');
  const ta = form.querySelector('[name=instructions]');
  if (ta.value.trim() && !confirm(t('tab.chat.studio.b.template_replace'))) return;
  const name = form.querySelector('[name=name]').value.trim() || tp.name;
  if (!form.querySelector('[name=name]').value.trim()) form.querySelector('[name=name]').value = tp.name;
  if (!form.querySelector('[name=emoji]').value.trim()) form.querySelector('[name=emoji]').value = tp.emoji || '';
  if (!form.querySelector('[name=description]').value.trim()) form.querySelector('[name=description]').value = tp.description || '';
  ta.value = String(tp.instructions || '').split('{name}').join(name);
  const st = form.querySelector('[name=starters]');
  if (!st.value.trim()) st.value = (tp.starters || []).join('\n');
  if ((tp.tools || []).length || tp.id === 'writer') {
    ST.builder.mode = tp.tools.length ? TOOLS_CUSTOM : TOOLS_NONE;
    ST.builder.selected = tp.tools.slice();
    form.querySelectorAll('input[name=toolsMode]').forEach(r => { r.checked = r.value === ST.builder.mode; });
    root.querySelector('.st-picker').hidden = ST.builder.mode !== TOOLS_CUSTOM;
    renderPicker();
  }
}

async function writeInstructions() {
  const b = ST.builder;
  const body = currentBody();
  b.busy = true;
  const btn = root.querySelector('[data-st="write"]');
  if (btn) { btn.disabled = true; btn.textContent = '✨ ' + t('tab.chat.studio.b.writing'); }
  try {
    const d = await assist('/v1/agents/instructions', { body: {
      name: body.name, description: body.description, instructions: body.instructions,
      tools: Array.isArray(body.tools) ? body.tools.slice(0, 100) : null, starters: body.starters, lang } });
    const ta = root && root.querySelector('[name=instructions]');
    if (ta) { b.prevInstr = ta.value; ta.value = d.instructions || ta.value; }
  } catch (e) { fail(e); }
  b.busy = false;
  if (!alive() || ST.page !== 'builder') return;
  // only the instructions row changes: keep the rest of the form as typed
  const row = root.querySelector('[data-st="write"]')?.parentElement;
  if (row) {
    const w = row.querySelector('[data-st="write"]');
    w.disabled = false; w.textContent = '✨ ' + t('tab.chat.studio.b.write');
    if (b.prevInstr !== null && !row.querySelector('[data-st="write-undo"]')) {
      w.insertAdjacentHTML('afterend', `<button type="button" class="btn" data-st="write-undo">${escHtml(t('tab.chat.studio.b.write_undo'))}</button>`);
    }
  }
}

/** A language's own name («English», «italiano»), the code when the browser cannot tell. */
function langName(code) {
  try { return new Intl.DisplayNames([code], { type: 'language' }).of(code) || code; } catch (e) { return code; }
}

/** SPEC §17.8: the agent's texts in another language it was installed with (a new version). */
async function switchLanguage(sel) {
  const a = ST.builder && ST.builder.agent;
  if (!a || sel.value === a.lang) return;
  if (!confirm(t('tab.chat.studio.b.lang_confirm', { lang: langName(sel.value) }))) { sel.value = a.lang || ''; return; }
  try {
    const saved = await assist(`/v1/agents/${enc(a.id)}/language`, { method: 'PUT', body: { lang: sel.value } });
    await ctx.reloadAgents();
    toast(t('tab.chat.studio.b.lang_done', { lang: langName(sel.value) }));
    const fresh = findAgent(saved.id) || saved;
    ST.builder.agent = fresh; ST.builder.base = agentForm(fresh); ST.builder.selected = ST.builder.base.tools.slice();
    ST.builder.mode = ST.builder.base.toolsMode; ST.builder.unmapped = fresh.unmapped_tools || [];
    render();
  } catch (err) { fail(err); sel.value = a.lang || ''; }
}

async function versionsModal() {
  const a = ST.builder.agent;
  let d;
  try { d = await assist(`/v1/agents/${enc(a.id)}/versions`); } catch (e) { fail(e); return; }
  const rows = (d.versions || []).map((v, i) => `<li class="chat-auto-item"><div class="chat-auto-row">
      <strong>${escHtml(t('tab.chat.studio.v.n', { n: String(v.n) }))}</strong>
      <span class="chat-auto-dim">${escHtml(when(v.created_at))}${v.created_by ? ' · ' + escHtml(v.created_by) : ''}</span>`
      + (v.note ? badge(v.note, 'idle') : '') + (i === 0 ? badge(t('tab.chat.studio.v.current'), 'ok') : '') + `
      <span class="chat-grow"></span>
      ${i === 0 ? '' : `<button type="button" class="btn" data-restore="${escHtml(String(v.n))}">${escHtml(t('tab.chat.studio.v.restore'))}</button>`}</div>
      <div class="chat-auto-dim">${escHtml(v.snapshot?.name || '')} — ${escHtml(String(v.snapshot?.instructions || '').slice(0, 160))}</div></li>`).join('');
  const bk = modal(`<h2 id="st-v-h">${escHtml(t('tab.chat.studio.b.versions'))}</h2>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.v.hint'))}</p>
    <ul class="chat-auto-list">` + (rows || `<li class="chat-auto-empty">${escHtml(t('tab.chat.studio.v.empty'))}</li>`) + `</ul>
    <div class="chat-form-actions"><span class="chat-grow"></span><button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button></div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'st-v-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.addEventListener('click', async e => {
    const r = e.target.closest('[data-restore]');
    if (!r) return;
    if (!confirm(t('tab.chat.studio.v.confirm', { n: r.dataset.restore }))) return;
    try {
      const saved = await assist(`/v1/agents/${enc(a.id)}/versions/${enc(r.dataset.restore)}/restore`, { method: 'POST' });
      bk.remove();
      await ctx.reloadAgents();
      toast(t('tab.chat.studio.v.restored', { n: r.dataset.restore }));
      const fresh = findAgent(saved.id) || saved;
      ST.builder.agent = fresh; ST.builder.base = agentForm(fresh); ST.builder.selected = ST.builder.base.tools.slice();
      ST.builder.mode = ST.builder.base.toolsMode; ST.builder.unmapped = fresh.unmapped_tools || [];
      render();
    } catch (err) { fail(err); }
  });
}

function download(name, obj) {
  const blob = new Blob([JSON.stringify(obj, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = name;
  document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportAgent(id) {
  try {
    const p = await assist(`/v1/agents/${enc(id)}/export`);
    download(SX.exportFileName(p.name), p);
  } catch (e) { fail(e); }
}

async function importFile(file) {
  if (!file) return;
  if (file.size > SX.BUNDLE_MAX_BYTES) { toast(t('tab.chat.studio.imp.size')); return; }
  const text = await file.text();
  const r = SX.parseImport(text);
  if (r.error) { toast(t(`tab.chat.studio.imp.${r.error}`)); return; }
  let plan;
  try { plan = await assist('/v1/agents/import/bundle', { body: { bundle: r.bundle, dry_run: true } }); } catch (e) { fail(e); return; }
  const c = SX.importCounts(plan.results);
  const single = !Array.isArray(r.bundle) && !('format' in r.bundle);
  if (single && !c.conflicts && !c.error) {
    // one preset file, nothing to decide: installed in my language (§17.8)
    const p = SX.parsePreset(text);
    if (p.error) { toast(t(`tab.chat.studio.imp.${p.error}`)); return; }
    try {
      const a = await assist('/v1/agents/import', { body: { preset: p.preset, lang } });
      await ctx.reloadAgents();
      toast(t('tab.chat.studio.imp.done', { name: a.name }));
      openBuilder(findAgent(a.id) || a);
    } catch (e) { fail(e); }
    return;
  }
  importModal(r.bundle, plan.results || []);
}

function importModal(bundle, results) {
  const modeSel = r => `<select data-imp="${escHtml(String(r.index))}">`
    + SX.IMPORT_MODES.map(m => `<option value="${escHtml(m)}"${m === r.action ? ' selected' : ''}>${escHtml(t(`tab.chat.studio.imp.mode.${m}`))}</option>`).join('')
    + '</select>';
  const rowsHtml = results.map(r => {
    let stateHtml;
    if (r.action === 'error') stateHtml = badge(t('tab.chat.studio.imp.error', { code: r.error || '?' }), 'err');
    else if (r.target) stateHtml = badge(t('tab.chat.studio.imp.exists', { name: r.target.name }), 'warn') + ' ' + modeSel(r);
    else stateHtml = badge(t('tab.chat.studio.imp.new'), 'ok');
    const extra = [];
    if ((r.unmapped_tools || []).length) extra.push(t('tab.chat.studio.imp.unmapped', { list: r.unmapped_tools.join(', ') }));
    if ((r.missing_servers || []).length) extra.push(t('tab.chat.studio.imp.relink', { list: r.missing_servers.join(', ') }));
    if (r.knowledge) extra.push(t('tab.chat.studio.imp.knowledge', { n: String(r.knowledge) }));
    return `<li class="chat-auto-item"><div class="chat-auto-row"><strong>${escHtml(r.name || '?')}</strong>
      <span class="chat-grow"></span>${stateHtml}</div>`
      + extra.map(x => `<small class="chat-auto-dim">${escHtml(x)}</small>`).join('<br>') + '</li>';
  }).join('');
  const bk = modal(`<h2 id="st-imp-h">${escHtml(t('tab.chat.studio.imp.title'))}</h2>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.imp.lead', { n: String(results.length) }))}</p>
    <ul class="chat-auto-list">${rowsHtml}</ul>
    <div class="chat-form-actions"><span class="chat-grow"></span>
      <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-go>${escHtml(t('tab.chat.studio.imp.go'))}</button></div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'st-imp-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('[data-go]').onclick = async e => {
    e.target.disabled = true;
    const chosen = {};
    bk.querySelectorAll('select[data-imp]').forEach(s => { chosen[s.dataset.imp] = s.value; });
    try {
      const out = await assist('/v1/agents/import/bundle',
        { body: { bundle, on_conflict: 'copy', decisions: SX.importDecisions(results, chosen) } });
      const c = out.counts || {};
      bk.remove();
      toast(t('tab.chat.studio.imp.result', { n: String((c.create || 0) + (c.copy || 0) + (c.overwrite || 0)),
        skip: String(c.skip || 0), error: String(c.error || 0) }));
      await ctx.reloadAgents();
      render();
    } catch (err) { fail(err); e.target.disabled = false; }
  };
}

async function hubUpdateModal(id) {
  const a = findAgent(id);
  let pv;
  try { pv = await assist(`/v1/agents/${enc(id)}/hub-update`); } catch (e) { fail(e); return; }
  const name = a ? a.name : '';
  const changes = SX.updateChanges(pv.changes).map(c => `<li class="chat-auto-item"><div class="chat-auto-row">
      <strong>${escHtml(t(`tab.chat.studio.upd.f.${c.field}`))}</strong><span class="chat-grow"></span>
      ${badge(t(`tab.chat.studio.upd.who.${c.who}`), c.who === 'conflict' ? 'warn' : (c.who === 'mine' ? 'idle' : 'ok'))}</div></li>`).join('');
  const toolsHtml = (pv.new_tools || []).map(x => `<label class="chat-check"><input type="checkbox" data-upd-tool="${escHtml(x.tool)}"> ${escHtml(x.tool)}${x.group ? ' · ' + escHtml(x.group) : ''}</label>`).join('');
  const bk = modal(`<h2 id="st-upd-h">${escHtml(t('tab.chat.studio.upd.title', { name }))}</h2>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.upd.versions', { cur: pv.current.version || (pv.current.sha256 || '').slice(0, 8), latest: pv.latest.version || (pv.latest.sha256 || '').slice(0, 8) }))}</p>
    <ul class="chat-auto-list">${changes || `<li class="chat-auto-empty">${escHtml(t('tab.chat.studio.upd.none'))}</li>`}</ul>`
    + (toolsHtml ? `<fieldset class="st-upd-tools"><legend>${escHtml(t('tab.chat.studio.upd.new_tools'))}</legend>${toolsHtml}</fieldset>` : '')
    + (toolsHtml && !pv.verified ? note(t('tab.chat.studio.upd.unverified'), 'warn') : '')
    + (pv.wants_all_tools ? note(t('tab.chat.studio.upd.all_tools'), 'idle') : '')
    + ((pv.removed_tools || []).length ? note(t('tab.chat.studio.upd.removed', { list: pv.removed_tools.join(', ') }), 'idle') : '')
    + (pv.can_merge ? '' : note(t('tab.chat.studio.upd.no_base'), 'warn')) + `
    <div class="chat-form-actions chat-auto-actions">
      <button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button><span class="chat-grow"></span>
      <button type="button" class="btn" data-upd="ignore">${escHtml(t('tab.chat.studio.upd.ignore'))}</button>
      <button type="button" class="btn" data-upd="replace">${escHtml(t('tab.chat.studio.upd.replace'))}</button>
      ${pv.can_merge ? `<button type="button" class="btn btn--primary" data-upd="merge">${escHtml(t('tab.chat.studio.upd.merge'))}</button>` : ''}</div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'st-upd-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.addEventListener('click', async e => {
    const b = e.target.closest('[data-upd]');
    if (!b) return;
    const mode = b.dataset.upd;
    if (mode === 'replace' && !confirm(t('tab.chat.studio.upd.replace_confirm'))) return;
    const accept = [...bk.querySelectorAll('[data-upd-tool]:checked')].map(x => x.dataset.updTool);
    b.disabled = true;
    try {
      const out = await assist(`/v1/agents/${enc(id)}/hub-update`, { body: { mode, sha256: pv.latest.sha256,
        commit: pv.latest.commit || null, accept_tools: mode === 'ignore' ? [] : accept,
        confirm_unverified: accept.length > 0 } });
      bk.remove();
      if (mode === 'ignore') toast(t('tab.chat.studio.upd.ignored'));
      else if ((out.conflicts || []).length) toast(t('tab.chat.studio.upd.done_conflicts', { name,
        list: out.conflicts.map(f => t(`tab.chat.studio.upd.f.${f}`)).join(', ') }));
      else toast(t('tab.chat.studio.upd.done', { name }));
      await ctx.reloadAgents();
      hubUi.load();
      render();
    } catch (err) { fail(err); b.disabled = false; }
  });
}

async function duplicate(id) {
  const a = findAgent(id);
  try {
    const copy = await assist(`/v1/agents/${enc(id)}/duplicate`,
      { body: { name: t('tab.chat.gallery.copy_of', { name: a ? a.name : '' }).slice(0, 80) } });
    await ctx.reloadAgents();
    openBuilder(findAgent(copy.id) || copy);
  } catch (e) { fail(e); }
}

function leaveBuilder() {
  if (ST.page === 'builder') disposeTest();
  if (ST.page !== 'builder') return;
  ST.builder = null;
}

// ── test chat (the unsaved agent) ───────────────────────────────────────────

function testHtml() {
  const rows = T.msgs.map(m => `<div class="st-msg st-msg--${escHtml(m.role)}">`
    + (m.role === 'assistant' ? '<div class="chat-md">' + renderMarkdown(m.text || '') + '</div>' : `<p>${escHtml(m.text)}</p>`)
    + (m.error ? `<small class="chat-auto-err">${escHtml(m.error)}</small>` : '') + '</div>').join('');
  const live = T.turn ? `<div class="st-msg st-msg--assistant st-msg--live">`
    + (T.turn.text ? '<div class="chat-md">' + renderMarkdown(T.turn.text) + '</div>' : `<p class="chat-auto-dim">${escHtml(T.turn.status || t('tab.chat.studio.test.thinking'))}</p>`) + '</div>' : '';
  return `<div class="st-test-head"><strong>${escHtml(t('tab.chat.studio.test.title'))}</strong><span class="chat-grow"></span>
      <button type="button" class="btn" data-st="test-reset"${T.msgs.length ? '' : ' disabled'}>${escHtml(t('tab.chat.studio.test.reset'))}</button></div>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.test.hint'))}</p>
    <div class="st-test-log" aria-live="polite">` + (rows || live ? rows + live : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.test.empty'))}</p>`) + `</div>
    ${T.note ? note(T.note, 'idle') : ''}
    <form class="st-test-form" data-st-form="test">
      <textarea class="st-test-input" rows="2" maxlength="8000" placeholder="${escHtml(t('tab.chat.studio.test.placeholder'))}"
        aria-label="${escHtml(t('tab.chat.studio.test.placeholder'))}"${T.turn ? ' disabled' : ''}></textarea>
      <button class="btn btn--primary"${T.turn ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.test.send'))}</button>
    </form>`;
}

function renderTest() {
  const box = root && root.querySelector('.st-test');
  if (!box) return;
  const typed = box.querySelector('.st-test-input')?.value || '';
  box.innerHTML = testHtml();
  const input = box.querySelector('.st-test-input');
  if (input) { input.value = typed; if (!T.turn) input.focus(); }
  const log = box.querySelector('.st-test-log');
  if (log) log.scrollTop = log.scrollHeight;
}

function testSocket() {
  if (!T.sock) {
    T.sock = new ChatSocket({ lang, onMessage: onTestMessage, onState: () => {}, space: ctx && ctx.spaceId });
  }
  return T.sock;
}

function onTestMessage(msg) {
  if (msg.type === 'device_action') {
    T.sock?.send({ type: 'action_result', id: msg.id, ok: false, error: 'unsupported' });
    return;
  }
  if (msg.type === 'approval_request') { T.note = t('tab.chat.studio.test.approval'); renderTest(); return; }
  if (!T.turn) return;
  if (!T.turn.apply(msg)) return;
  if (T.turn.done) {
    const tr = T.turn;
    T.msgs.push({ role: 'assistant', text: tr.text,
      error: tr.error && !tr.cancelled ? (ctx.errorText({ code: tr.error.code, message: tr.error.message })) : '' });
    T.turn = null;
  }
  renderTest();
}

async function testSend(text) {
  if (T.turn || !text.trim()) return;
  const body = currentBody();
  T.note = '';
  try {
    if (!T.conv) {
      T.conv = await assist('/v1/history/conversations',
        { body: { title: t('tab.chat.studio.test.conv_title', { name: body.name || t('tab.chat.agents.new') }).slice(0, 200) } });
    }
  } catch (e) { fail(e); return; }
  const turnId = newTurnId();
  T.turn = new TurnState(turnId);
  T.msgs.push({ role: 'user', text });
  renderTest();
  const box = root.querySelector('.st-test-input');
  if (box) box.value = '';
  try {
    await testSocket().sendAll([{ type: 'text', turn_id: turnId, text, conversation_id: T.conv.id,
      agent_draft: SX.draftFromBody(body) }]);
  } catch (e) {
    T.msgs.push({ role: 'assistant', text: '', error: ctx.errorText({ code: 'ws.closed' }) });
    T.turn = null;
    renderTest();
  }
}

/** The test conversation is scratch: deleted when the test restarts or the builder closes. */
function disposeTest() {
  if (T.turn && T.sock) T.sock.send({ type: 'cancel', turn_id: T.turn.turnId });
  if (T.conv) assist(`/v1/history/conversations/${enc(T.conv.id)}`, { method: 'DELETE' }).catch(() => {});
  if (T.sock) T.sock.close();
  T.sock = null; T.conv = null; T.msgs = []; T.turn = null; T.note = '';
}

// ── events ──────────────────────────────────────────────────────────────────

async function onClick(e) {
  const x = e.target;
  const sub = x.closest('[data-st-sub],[data-st-sub-go]');
  if (sub) {
    const to = sub.dataset.stSub || sub.dataset.stSubGo;
    if (ST.page === 'builder' && sub.dataset.stSubGo && !confirm(t('tab.chat.studio.b.leave'))) return;
    show(to);
    if (to === 'presets' || to === 'skills') hubUi.load();
    if (to === 'sources') loadSources().then(() => { if (alive() && ST.sub === 'sources' && ST.page === 'list') render(); });
    if (to === 'presets') reloadPresets().then(() => { if (alive() && ST.sub === 'presets' && ST.page === 'list') render(); });
    if (to === 'skills') skillsUi.load();
    if (panels.isPanel(to)) { const pn = panels.getPanel(to); if (pn.load) pn.load(); }
    if (to === 'agents') loadBackups().then(() => { if (alive() && ST.sub === 'agents' && ST.page === 'list') render(); });
    return;
  }
  if ((ST.sub === 'presets' || ST.sub === 'skills') && hubUi.onClick(e)) return;
  if (ST.sub === 'skills' && skillsUi.onClick(e)) return;
  if (panels.onClick(ST.sub, e)) return;
  const b = x.closest('[data-st]');
  if (!b) return;
  const id = b.dataset.id;
  switch (b.dataset.st) {
    case 'new': openBuilder(null); break;
    case 'import': root.querySelector('.st-file')?.click(); break;
    case 'edit': { const a = findAgent(id); if (a) openBuilder(a); break; }
    case 'chat': leaveBuilder(); ctx.startChat(id); break;
    case 'dup': duplicate(id); break;
    case 'export': exportAgent(id); break;
    case 'export-all': exportAll(); break;
    case 'backup-run': runBackup(b); break;
    case 'untrash': untrash(id); break;
    case 'purge': purge(id); break;
    case 'hub-update': hubUpdateModal(id); break;
    case 'export-form': {
      const body = currentBody();
      download(SX.exportFileName(body.name), SX.presetFromAgent(body));
      break;
    }
    case 'back':
      leaveBuilder();
      ST.page = 'list'; ST.add = null;
      render();
      break;
    case 'from-template': {
      const tp = ((ST.agentTpl && ST.agentTpl.templates) || []).find(v => v.id === id);
      if (!tp) return;
      await openBuilder(null, { draft: { name: tp.name, emoji: tp.emoji, description: tp.description,
        instructions: String(tp.instructions || '').split('{name}').join(tp.name), starters: tp.starters,
        tools: tp.tools.length || tp.id === 'writer' ? tp.tools : null } });
      break;
    }
    case 'install': {
      b.disabled = true;
      try {
        const a = await assist(`/v1/agents/presets/${enc(id)}/install`, { body: { lang } });
        await ctx.reloadAgents(); await reloadPresets();
        toast(t('tab.chat.studio.installed', { name: a.name }));
        openBuilder(findAgent(a.id) || a);
      } catch (err) { fail(err); b.disabled = false; }
      break;
    }
    case 'cat-add': case 'cat-remove': {
      b.disabled = true;
      try {
        await assist(`/v1/agents/${enc(id)}/add`, { method: b.dataset.st === 'cat-add' ? 'POST' : 'DELETE', body: b.dataset.st === 'cat-add' ? {} : undefined });
        await ctx.reloadAgents(); await reloadPublished(); render();
      } catch (err) { fail(err); b.disabled = false; }
      break;
    }
    case 'source': openSource(id); break;
    case 'add': {
      const tp = tplOf(id);
      if (!tp) return;
      leaveBuilder();
      ST.page = 'add'; ST.add = { tpl: tp, probe: null };
      render();
      break;
    }
    case 'probe': probeAdd(); break;
    case 'make-agent': makeAgent(id); break;
    case 'src-test': {
      b.disabled = true;
      try {
        const r = await assist(`/v1/mcp/servers/${enc(ST.source.server.id)}/test`, { body: {} });
        toast(r.ok ? t('tab.chat.mcp.probe_ok', { name: r.server_info?.name || '?', transport: r.transport || '?',
          count: String(r.tools_count ?? 0), ms: String(r.ms ?? 0) })
          : t('tab.chat.mcp.probe_fail', { code: r.error?.code || '?', message: r.error?.message || '' }));
      } catch (err) { fail(err); }
      openSource(ST.source.server.id, false).then(() => loadSources());
      break;
    }
    case 'src-refresh': ST.catalogue = null; openSource(ST.source.server.id, true); break;
    case 'oauth-connect': oauthConnect(); break;
    case 'oauth-disconnect': {
      const s = ST.source.server;
      if (!confirm(t('tab.chat.mcp.oauth.disconnect_confirm', { name: s.name }))) return;
      try { await assist(`/v1/mcp/servers/${enc(s.id)}/oauth/disconnect`, { body: {} }); ST.oauthNote = null; } catch (err) { fail(err); }
      await loadSources();
      openSource(s.id);
      break;
    }
    case 'src-del': {
      const s = ST.source.server;
      if (!confirm(t('tab.chat.mcp.delete_confirm', { name: s.name }))) return;
      try { await assist(`/v1/mcp/servers/${enc(s.id)}`, { method: 'DELETE' }); } catch (err) { fail(err); return; }
      ST.source = null; ST.page = 'list'; ST.catalogue = null;
      await loadSources(); render();
      break;
    }
    case 'write': writeInstructions(); break;
    case 'write-undo': {
      const ta = root.querySelector('[name=instructions]');
      if (ta && ST.builder.prevInstr !== null) { ta.value = ST.builder.prevInstr; ST.builder.prevInstr = null; b.remove(); }
      break;
    }
    case 'versions': versionsModal(); break;
    case 'delete': {
      const a = ST.builder.agent;
      if (!confirm(t('tab.chat.agents.delete_confirm', { name: a.name }))) return;
      try { await assist(`/v1/agents/${enc(a.id)}`, { method: 'DELETE' }); } catch (err) { fail(err); return; }
      toast(t('tab.chat.studio.trash.moved', { name: a.name }));
      leaveBuilder(); ST.page = 'list'; ST.trash = null;
      await ctx.reloadAgents(); await loadBackups(); render();
      break;
    }
    case 'copy-space': {
      const a = ST.builder && ST.builder.agent;
      const sel = root.querySelector('select[data-st-c="copyspace"]');
      if (!a || !sel || !sel.value) break;
      try {
        const cp = await assist(`/v1/agents/${enc(a.id)}/copy-to-space`, { method: 'POST', body: { space_id: sel.value } });
        const dropped = (cp.unmapped_tools || []).length;
        toast(t('tab.chat.studio.b.space_copied', { n: String(dropped) }));
      } catch (err) { fail(err); }
      break;
    }
    case 'prop-approve':
    case 'prop-reject': {
      try {
        if (b.dataset.st === 'prop-approve') await assist(`/v1/agents/proposals/${enc(b.dataset.id)}/approve`, { method: 'POST' });
        else await assist(`/v1/agents/proposals/${enc(b.dataset.id)}/reject`, { method: 'POST' });
        toast(t(b.dataset.st === 'prop-approve' ? 'tab.chat.studio.auto.approved' : 'tab.chat.studio.auto.rejected'));
      } catch (err) { fail(err); }
      loadProposals();
      break;
    }
    case 'group-mode': {
      const g = groupByKey(b.dataset.key);
      if (g) {
        ST.builder.selected = SX.setGroupMode(ST.builder.selected, g, b.dataset.mode);
        (ST.builder.openGroups || (ST.builder.openGroups = new Set())).add(g.key);
        if (b.dataset.mode === 'none') ST.builder.openGroups.delete(g.key);
      }
      renderPicker();
      break;
    }
    case 'drop-tool': {
      ST.builder.selected = ST.builder.selected.filter(n => n !== b.dataset.name);
      renderPicker();
      break;
    }
    case 'test-reset': disposeTest(); renderTest(); break;
    case 'test-toggle': root.querySelector('.st-builder')?.classList.toggle('st-builder--test'); break;
    default: break;
  }
}

async function onChange(e) {
  if (ST.sub === 'skills' && skillsUi.onChange(e)) return;
  if ((ST.sub === 'presets' || ST.sub === 'skills') && hubUi.onChange(e)) return;
  const x = e.target;
  if (x.matches('.st-file')) { const f = x.files && x.files[0]; x.value = ''; importFile(f); return; }
  if (x.name === 'visibility' && ST.builder) { loadShare(); return; }
  if (x.name === 'toolsMode' && ST.builder) {
    ST.builder.mode = x.value;
    const box = root.querySelector('.st-picker');
    if (box) box.hidden = x.value !== TOOLS_CUSTOM;
    return;
  }
  if (x.name === 'autonomy') {
    root.querySelectorAll('.st-auto-opt').forEach(l => l.classList.toggle('is-on', l.contains(x)));
    const note = root.querySelector('[data-st-auto-note]');
    if (note) note.hidden = x.value === 'off';
    return;
  }
  const c = x.dataset && x.dataset.stC;
  if (!c) return;
  if (c === 'auth-type') {
    for (const blk of root.querySelectorAll('[data-auth-block]')) {
      blk.hidden = blk.dataset.authBlock === 'oauth' ? x.value !== 'oauth' : x.value !== 'header';
    }
    return;
  }
  if (c === 'template') { applyTemplate(x.value); x.value = ''; return; }
  if (c === 'share-person' && ST.builder) {
    const s = new Set(ST.builder.sharedWith || []);
    if (x.checked) s.add(x.dataset.id); else s.delete(x.dataset.id);
    ST.builder.sharedWith = Array.from(s);
    loadShare();
    return;
  }
  if (c === 'share-household' && ST.builder) {
    if (x.checked && !confirm(t('tab.chat.studio.share.household_confirm', { slug: x.dataset.slug }))) { x.checked = false; return; }
    if (x.checked) ST.builder.household.add(x.dataset.slug); else ST.builder.household.delete(x.dataset.slug);
    loadShare();
    return;
  }
  if (c === 'agent-lang') { switchLanguage(x); return; }
  if (c === 'tool') {
    const g = groupByKey(x.dataset.key);
    ST.builder.selected = SX.toggleTool(ST.builder.selected, x.dataset.name, g, x.checked);
    keepOpen(x); renderPicker(); loadShare();
    return;
  }
  if (c === 'group') {
    const g = groupByKey(x.dataset.key);
    if (g) ST.builder.selected = SX.toggleGroup(ST.builder.selected, g, x.checked);
    keepOpen(x); renderPicker(); loadShare();
    return;
  }
  if (c === 'approval') {
    // Server-wide: the same tool asks (or not) for every agent and for ERI.
    if (!x.checked && !confirm(t('tab.chat.mcp.trusted_confirm'))) { x.checked = true; return; }
    try {
      await assist(`/v1/mcp/servers/${enc(x.dataset.sid)}/tools/${enc(x.dataset.tool)}`,
        { method: 'PATCH', body: { trusted: !x.checked } });
      await loadCatalogue(true);
      keepOpen(x); renderPicker();
    } catch (err) { fail(err); x.checked = !x.checked; }
    return;
  }
  if (c === 'tool-enabled') patchSourceTool(x.dataset.tool, { enabled: x.checked });
  else if (c === 'tool-risk') patchSourceTool(x.dataset.tool, { risk: x.value });
  else if (c === 'tool-approval') {
    if (!x.checked && !confirm(t('tab.chat.mcp.trusted_confirm'))) { x.checked = true; return; }
    patchSourceTool(x.dataset.tool, { trusted: !x.checked });
  } else if (c === 'src-enabled') patchSource({ enabled: x.checked });
  else if (c === 'src-offer') patchSource({ offer_to_eri: x.checked });
}

function keepOpen(x) {
  const d = x.closest('.st-group');
  if (d && ST.builder) (ST.builder.openGroups || (ST.builder.openGroups = new Set())).add(d.dataset.key);
}

/** A tool group folded or unfolded by hand stays so across re-renders. */
function onToggle(e) {
  const d = e.target;
  if (!(d instanceof HTMLElement) || d.tagName !== 'DETAILS' || !d.dataset.key || !ST.builder) return;
  const open = ST.builder.openGroups || (ST.builder.openGroups = new Set());
  if (d.open) open.add(d.dataset.key); else open.delete(d.dataset.key);
}

function onInput(e) { skillsUi.onInput(e); /* forms keep their own values; the skills search filters in place */ }

function onSubmit(e) {
  const f = e.target.dataset.stForm;
  if (!f) return;
  e.preventDefault();
  if (f === 'agent') saveBuilder();
  else if (f === 'skill') skillsUi.submit(e.target);
  else if (f === 'skill-import') skillsUi.submitImport(e.target);
  else if (f === 'skill-collection') skillsUi.submitCollection(e.target);
  else if (f === 'add') saveAdd();
  else if (f === 'oauth-client') saveOauthClient(e.target);
  else if (f === 'backup') saveBackup(e.target);
  else if (f === 'test') testSend(root.querySelector('.st-test-input')?.value || '');
}

function onKey(e) {
  // Enter sends in the test chat, Shift+Enter is a new line (like the chat)
  if (e.key === 'Enter' && !e.shiftKey && e.target.matches('.st-test-input')) {
    e.preventDefault();
    testSend(e.target.value);
  }
}

