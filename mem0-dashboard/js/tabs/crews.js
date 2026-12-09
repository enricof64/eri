// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Crews (SPEC §854): teams of agents. List, editor (members, agent, model, where it runs, autonomy, human gate), run with the
 * live state of each member and the human gate. Everything is a view of `/v1/crews`; the server decides every rule. Off unless
 * the server has CREWS on: the menu does not list the section then (js/app.js probes it).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, spinner, empty, agoText, icon } from '../ui.js';
import { t, has, lang } from '../i18n.js';
import * as M from './crews-model.js';

let root;
let S = { showOrig: new Set(), pollN: 0, crews: [], modes: [], templates: [], lastRun: {}, view: 'list', draft: null, crewId: '', run: null, job: '', timer: null, msg: '' };

const templatesPath = () => `/templates?lang=${encodeURIComponent(lang)}`;     // the texts come in the person's language (SPEC §854.18)
const call = (path, opts = {}) => assist('/v1/crews' + path, { space: false, ...opts });

/** One GET, shared by the section and the menu probe. */
export async function probe() {
  return call(templatesPath());
}

const opt = (v, label, cur) => `<option value="${escHtml(v)}"${v === cur ? ' selected' : ''}>${escHtml(label)}</option>`;
const levelLabel = l => t(`tab.crews.level.${l}`);
const KIND_ICON = { chat: 'chat', coding: 'code', remote: 'terminal' };

function agentSelect(cur, group, key) {
  const rowsHtml = S.modes.map(m => opt(m.id, `${m.name} · ${t(`tab.crews.runs_on.${m.runs_on}`)}`, cur)).join('');
  return `<select class="input" data-${escHtml(group)}="${escHtml(key)}"><option value="">${escHtml(t('tab.crews.pick_agent'))}</option>${rowsHtml}</select>`;
}

/** Where a member runs, as a small badge: the kind's icon and its short name. */
const whereBadge = kind => `<span class="cw-badge" data-kind="${escHtml(kind)}">${icon(KIND_ICON[kind] || 'chat', { size: 14 })}${escHtml(t(`tab.crews.where.${kind}`))}</span>`;
const levelPill = l => `<span class="cw-pill" data-tone="${l === 'classic' ? 'ok' : l === 'plan' ? 'info' : 'warn'}">${escHtml(levelLabel(l))}</span>`;

/** The flow as a row of step chips with arrows; a review loop closes on itself; «all at once» has no arrows. */
function flowVisual(type, ids, rounds) {
  if (!ids.length) return `<div class="cw-flow cw-flow--empty">${escHtml(t('tab.crews.flow_none'))}</div>`;
  const chip = id => `<span class="cw-step">${escHtml(id)}</span>`;
  const arrowHtml = `<span class="cw-arrow">${icon('arrow_forward', { size: 14 })}</span>`;
  if (type === 'fanout') {
    const plusHtml = ids.map(chip).join('<span class="cw-plus">+</span>');
    return `<div class="cw-flow" data-flow="fanout">${plusHtml}</div>`;
  }
  if (type === 'review_loop' && ids.length >= 2) {
    const headHtml = ids.slice(0, -2).map(chip).join(arrowHtml);
    const tailHtml = `${chip(ids[ids.length - 2])}${arrowHtml}${chip(ids[ids.length - 1])}`;
    const loopHtml = `<span class="cw-loop">${tailHtml}<span class="cw-loop-tag">${icon('sync', { size: 14 })}${escHtml(t('tab.crews.loop_rounds', { n: rounds || 2 }))}</span></span>`;
    return `<div class="cw-flow" data-flow="review_loop">${headHtml}${headHtml ? arrowHtml : ''}${loopHtml}</div>`;
  }
  const stepsHtml = ids.map(chip).join(arrowHtml);
  return `<div class="cw-flow" data-flow="pipeline">${stepsHtml}</div>`;
}

function memberChips(slots) {
  return slots.map(s => `<span class="cw-chip" data-kind="${escHtml(s.kind)}">${icon(KIND_ICON[s.kind] || 'chat', { size: 14 })}${escHtml(s.id)}</span>`).join('');
}

function listView() {
  const newBtnHtml = `<span class="cw-actions"><button type="button" class="btn btn-primary" data-crew-new="">${icon('add', { size: 18 })} ${escHtml(t('tab.crews.new'))}</button>
    <button type="button" class="btn" data-crew-gallery="">${icon('auto_awesome', { size: 18 })} ${escHtml(t('tab.crews.from_hub'))}</button></span>`;
  let h = `<div class="cw-page"><div class="cw-head"><div><div class="cw-title">${escHtml(t('crews.name'))}</div>
    <div class="cw-note">${escHtml(t('tab.crews.intro'))}</div></div>${S.crews.length ? newBtnHtml : ''}</div>`;
  if (!S.crews.length) {
    h += `<div class="cw-card cw-empty-card">${icon('smart_toy', { size: 40 })}<div class="cw-card-title">${escHtml(t('tab.crews.empty'))}</div>
      <div class="cw-note">${escHtml(t('tab.crews.empty_hint'))}</div>${newBtnHtml}</div>`;
  }
  h += '<div class="cw-list">';
  for (const c of S.crews) {
    const last = S.lastRun[c.id];
    const when = c.updated_at ? agoText(Number(c.updated_at) * 1000) : '';
    const lastHtml = last ? `<span class="cw-pill" data-tone="${escHtml(M.STATE_TONE[last] || 'muted')}">${escHtml(t(`tab.crews.state.${last}`))}</span>` : '';
    const flowHtml = flowVisual(c.flow.type, c.flow.steps, c.flow.max_rounds);
    const chipsHtml = memberChips(c.slots);
    const levelHtml = levelPill(c.autonomy);
    h += `<div class="cw-card" data-crew="${escHtml(c.id)}">
      <div class="cw-card-top"><div class="cw-card-title">${escHtml(c.name)}</div>${lastHtml}</div>
      ${c.description ? `<div class="cw-note">${escHtml(c.description)}</div>` : ''}
      ${flowHtml}
      <div class="cw-chips">${chipsHtml}</div>
      <div class="cw-card-foot"><span class="cw-meta">${levelHtml}${when ? ` <span class="cw-note">${escHtml(t('tab.crews.updated', { when }))}</span>` : ''}</span>
        <button type="button" class="btn btn-sm" data-crew-edit="${escHtml(c.id)}">${escHtml(t('tab.crews.open'))}</button></div></div>`;
  }
  return h + '</div></div>';
}

/** The gallery: the crew templates ERI fetches from the Hub (SPEC §854.18). Tapping one fills the editor; the person then picks the installed agent for each role. */
function galleryView() {
  const cardsHtml = S.templates.map(tp => {
    // the Hub is English: its texts come auto-translated (SPEC §854.18) and the person can flip a card to the original
    const orig = !!tp.auto_translated && S.showOrig.has(tp.id) && !!tp.original;
    const shown = orig ? { name: tp.original.name, description: tp.original.description, roles: tp.original.roles } : { name: tp.name, description: tp.description, roles: Object.fromEntries((tp.slots || []).map(x => [x.id, x.role])) };
    // a member's human label replaces its id on screen (the id stays internal): the dashboard's own translation of a well-known role, else the id
    const labelOf = Object.fromEntries((tp.slots || []).map(x => [x.id, has(`tab.crews.rolename.${x.id}`) ? t(`tab.crews.rolename.${x.id}`) : String(x.id)]));
    const slots = (tp.slots || []).map(x => ({ ...M.normalizeSlot(x), role: shown.roles[x.id] || '', label: labelOf[x.id] }));
    const ids = ((tp.flow && tp.flow.steps) || []).map(id => labelOf[id] || id);
    const rolesHtml = slots.map(x => {
      const whereHtml = whereBadge(x.kind);
      return `<li class="cw-role"><div class="cw-role-head"><b>${escHtml(x.label)}</b>${whereHtml}</div>${x.role ? `<div class="cw-note">${escHtml(x.role)}</div>` : ''}</li>`;
    }).join('');
    const tplFlowHtml = flowVisual(tp.flow && tp.flow.type, ids, tp.flow && tp.flow.max_rounds);
    const chipsHtml = memberChips(slots.map(x => ({ ...x, id: x.label })));
    const srcHtml = sourceBadge(tp) + autoBadge(tp, orig);
    return `<div class="cw-card cw-choice">
      <div class="cw-card-top"><div class="cw-card-title">${escHtml(shown.name || tp.id)}</div><span class="cw-badges">${srcHtml}</span></div>
      ${shown.description ? `<div class="cw-note">${escHtml(shown.description)}</div>` : ''}
      <div class="cw-chips">${chipsHtml}</div>
      ${tplFlowHtml}
      <ul class="cw-roles">${rolesHtml}</ul>
      <div class="cw-note">${escHtml(t('tab.crews.pick_note'))}</div>
      <button type="button" class="btn btn-primary" data-crew-template="${escHtml(tp.id)}">${escHtml(t('tab.crews.use_template'))}</button></div>`;
  }).join('');
  return `<div class="cw-page"><div class="cw-head"><div><div class="cw-title">${escHtml(t('tab.crews.gallery_title'))}</div>
    <div class="cw-note">${escHtml(t('tab.crews.gallery_hint'))}</div></div>
    <button type="button" class="btn btn-sm" data-back="">${icon('arrow_back', { size: 16 })} ${escHtml(t('tab.crews.back'))}</button></div>
    ${S.msg ? `<div class="cw-note settings-err">${escHtml(S.msg)}</div>` : ''}
    <div class="cw-list">${cardsHtml}</div></div>`;
}

/** «Auto-translated» (the Hub is English) with a toggle to the original; a template still being translated says so. */
function autoBadge(tp, orig) {
  if (tp.auto_translated) {
    const lbl = orig ? t('tab.crews.show_translation') : t('tab.crews.show_original');
    return `<button type="button" class="cw-badge cw-auto" data-crew-orig="${escHtml(tp.id)}" aria-pressed="${orig ? 'true' : 'false'}" title="${escHtml(lbl)}">${icon('translate', { size: 14 })}${escHtml(orig ? t('tab.crews.original') : t('tab.crews.auto_translated'))}</button>`;
  }
  return tp.translating ? `<span class="cw-badge cw-auto">${escHtml(t('tab.crews.translating'))}</span>` : '';
}

/** Where the template comes from: ERI's own, validated by ERI, or the community's. A template that did not come from a hub is ERI's. */
function sourceBadge(tp) {
  const k = tp.origin === 'eri' || tp.source === 'shipped' ? 'eri' : (tp.validated ? 'validated' : 'community');
  return `<span class="cw-badge cw-src" data-src="${escHtml(k)}">${escHtml(t(`tab.crews.src.${k}`))}</span>`;
}

function memberCard(s, i) {
  const remoteHtml = s.kind === 'remote'
    ? `<label class="cw-field">${escHtml(t('tab.crews.machine'))} <input class="input" data-f="machine" value="${escHtml(s.machine)}" placeholder="m_…"></label>
       <label class="cw-check"><input type="checkbox" data-f="opt_in"${s.opt_in ? ' checked' : ''}> ${escHtml(t('tab.crews.opt_in'))}</label>` : '';
  const levelOptsHtml = opt('', t('tab.crews.inherit'), s.consent) + M.LEVELS.map(l => opt(l, levelLabel(l), s.consent)).join('');
  const levelHtml = s.kind === 'chat' ? '' : `<label class="cw-field">${escHtml(t('tab.crews.autonomy'))}
      <select class="input" data-f="consent">${levelOptsHtml}</select></label>`;
  const eff = s.kind === 'chat' ? (s.consent === 'classic' ? 'classic' : '') : (s.consent || S.draft.autonomy);
  const gateOn = M.gated(S.draft, s);
  const gateHtml = gateOn
    ? `<div class="cw-gate-note">${icon('verified_user', { size: 16 })} ${escHtml(t('tab.crews.waits'))}</div>`
    : (s.kind === 'chat' ? `<div class="cw-note">${escHtml(t('tab.crews.chat_free'))}</div>` : '');
  const kindOptsHtml = M.KINDS.map(k => opt(k, t(`tab.crews.kind.${k}`), s.kind)).join('');
  const idx = Number(i);
  const kindHtml = whereBadge(s.kind);
  const agentHtml = agentSelect(s.agent, 'f', 'agent');
  return `<div class="cw-card cw-member" data-slot="${Number(idx)}">
    <div class="cw-card-top"><div class="cw-badges">${kindHtml}${eff ? levelPill(eff) : ''}${gateOn ? `<span class="cw-badge" data-gate-on="">${icon('verified_user', { size: 14 })}${escHtml(t('tab.crews.gate_short'))}</span>` : ''}</div>
      <button type="button" class="btn btn-sm btn-ghost" data-rm="${Number(idx)}" aria-label="${escHtml(t('tab.crews.remove'))}">${icon('delete', { size: 16 })} ${escHtml(t('tab.crews.remove'))}</button></div>
    <div class="cw-grid">
      <label class="cw-field">${escHtml(t('tab.crews.member_id'))}<input class="input" data-f="id" value="${escHtml(s.id)}" maxlength="24"></label>
      <label class="cw-field">${escHtml(t('tab.crews.runs_where'))}<select class="input" data-f="kind">${kindOptsHtml}</select></label>
      <label class="cw-field">${escHtml(t('tab.crews.agent'))}${agentHtml}</label>
      <label class="cw-field">${escHtml(t('tab.crews.model'))}<input class="input" data-f="model" value="${escHtml(s.model)}"></label>
      ${levelHtml}${remoteHtml}</div>
    ${gateHtml}
    <label class="cw-check"><input type="checkbox" data-f="human_gate"${s.human_gate ? ' checked' : ''}> ${escHtml(t('tab.crews.human_gate'))}</label>
    <label class="cw-check"><input type="checkbox" data-f="escalate"${s.escalate ? ' checked' : ''}> ${escHtml(t('tab.crews.escalate'))}</label>
    <label class="cw-field">${escHtml(t('tab.crews.role_label'))}<textarea class="input" data-f="role" rows="2" placeholder="${escHtml(t('tab.crews.role'))}">${escHtml(s.role)}</textarea></label></div>`;
}

function editView() {
  const d = S.draft;
  const crew = S.crews.find(c => c.id === S.crewId);
  const probsHtml = M.problems(d).map(k => `<li>${escHtml(t(`tab.crews.err.${k}`))}</li>`).join('');
  const stepsHtml = d.slots.map(s => {
    const on = d.flow.steps.includes(s.id);
    return `<label class="cw-chip cw-chip--pick${on ? ' on' : ''}"><input type="checkbox" data-step="${escHtml(s.id)}"${on ? ' checked' : ''}> ${escHtml(s.id)}</label>`;
  }).join('');
  const full = d.slots.length >= M.MAX_SLOTS;
  const ac = crew && crew.autoConfirm;
  const confirmHtml = ac && ac.needed && !ac.confirmed
    ? `<div class="cw-card cw-warn"><div class="cw-note settings-err">${escHtml(t('tab.crews.confirm_needed'))}</div>
       <button type="button" class="btn btn-sm" data-confirm-auto="">${escHtml(t('tab.crews.confirm_auto'))}</button></div>`
    : (ac && ac.needed ? `<div class="cw-note">${escHtml(t('tab.crews.confirmed', { who: ac.by, when: agoText(ac.at * 1000) }))}</div>` : '');
  const levelOptsHtml = M.LEVELS.map(l => opt(l, levelLabel(l), d.autonomy)).join('');
  const flowOptsHtml = M.FLOWS.map(f => opt(f, t(`tab.crews.flow.${f}`), d.flow.type)).join('');
  const leadAgentHtml = agentSelect(d.lead.agent, 'lead', 'agent');
  const membersHtml = d.slots.map(memberCard).join('');
  const flowHtml = flowVisual(d.flow.type, d.flow.steps, d.flow.max_rounds);
  const liveHtml = runView();
  const runHtml = S.crewId ? `<div class="cw-card"><div class="cw-card-title">${icon('arrow_forward', { size: 18 })} ${escHtml(t('tab.crews.run_title'))}</div>
      <textarea class="input" data-goal="" rows="3" placeholder="${escHtml(t('tab.crews.goal'))}"></textarea>
      <button type="button" class="btn btn-primary" data-run="">${escHtml(t('tab.crews.run'))}</button></div>` : '';
  return `<div class="cw-page"><div class="cw-head"><div class="cw-title">${escHtml(d.name || t('crews.name'))}</div>
      <button type="button" class="btn btn-sm" data-back="">${icon('arrow_back', { size: 16 })} ${escHtml(t('tab.crews.back'))}</button></div>
    ${S.msg ? `<div class="cw-note settings-err">${escHtml(S.msg)}</div>` : ''}
    <div class="cw-card"><div class="cw-grid">
      <label class="cw-field">${escHtml(t('tab.crews.name_ph'))}<input class="input" data-d="name" value="${escHtml(d.name)}" placeholder="${escHtml(t('tab.crews.name_ph'))}"></label>
      <label class="cw-field">${escHtml(t('tab.crews.default_autonomy'))}<select class="input" data-d="autonomy">${levelOptsHtml}</select></label>
      <label class="cw-field">${escHtml(t('tab.crews.lead'))}${leadAgentHtml}</label>
      <label class="cw-field">${escHtml(t('tab.crews.model'))}<input class="input" data-lead="model" value="${escHtml(d.lead.model)}"></label></div></div>
    <div class="cw-section">${escHtml(t('tab.crews.flow_title'))}</div>
    <div class="cw-card">${flowHtml}
      <div class="cw-grid">
        <label class="cw-field">${escHtml(t('tab.crews.flow_type'))}<select class="input" data-flow="type">${flowOptsHtml}</select></label>
        <label class="cw-field">${escHtml(t('tab.crews.parallel'))}<input class="input" type="number" min="1" max="4" data-d="max_parallel" value="${Number(d.max_parallel)}"></label></div>
      <div class="cw-note">${escHtml(t('tab.crews.steps'))}</div><div class="cw-chips">${stepsHtml}</div></div>
    <div class="cw-section">${escHtml(t('tab.crews.members'))}</div>
    ${membersHtml}
    <button type="button" class="btn btn-sm" data-add=""${full ? ' disabled' : ''}>${icon('add', { size: 16 })} ${escHtml(t('tab.crews.add_member'))}</button>
    ${probsHtml ? `<ul class="cw-note settings-err cw-probs">${probsHtml}</ul>` : ''}
    ${confirmHtml}
    <div class="cw-actions"><button type="button" class="btn btn-primary" data-save=""${probsHtml ? ' disabled' : ''}>${escHtml(t('tab.crews.save'))}</button></div>
    ${runHtml}
    <div id="crew-run">${liveHtml}</div></div>`;
}

function runView() {
  const v = S.run;
  if (!v) return '';
  const crew = M.normalizeCrew(S.crews.find(c => c.id === S.crewId));
  const direct = M.directOf(v);
  const rows = M.runRows(crew, v);
  const doneN = rows.filter(r => r.state === 'done').length;
  const pct = Math.round((doneN / (rows.length || 1)) * 100);
  const rowsHtml = rows.map(r => {
    const mine = direct.filter(d => d.slot === r.id).map(d => `<div class="cw-note">${escHtml(t('tab.crews.you'))}: ${escHtml(d.text)}</div><div class="cw-note">${escHtml(d.reply || '')}</div>`).join('');
    const kind = (crew.slots.find(s => s.id === r.id) || {}).kind;
    const boxHtml = kind === 'chat' ? `<details><summary>${escHtml(t('tab.crews.message_member'))}</summary>
      <textarea class="input" data-direct="${escHtml(r.id)}" rows="2" placeholder="${escHtml(t('tab.crews.direct_ph'))}"></textarea>
      <button type="button" class="btn btn-sm" data-direct-send="${escHtml(r.id)}">${escHtml(t('tab.crews.send'))}</button></details>` : '';
    return `<div class="cw-run-row" data-state="${escHtml(r.state)}">
    <div class="cw-card-top"><span class="cw-card-title">${escHtml(r.id)}</span>
      <span class="cw-pill" data-tone="${escHtml(M.STATE_TONE[r.state] || 'muted')}">${escHtml(t(`tab.crews.state.${r.state}`))}${r.steps ? ' · ' + escHtml(t('tab.crews.steps_n', { n: r.steps })) : ''}</span></div>
      ${r.text ? `<details><summary>${escHtml(t('tab.crews.output'))}</summary><pre class="cw-pre">${escHtml(r.text)}</pre></details>` : ''}${mine}${boxHtml}</div>`;
  }).join('');
  const g = M.gateOf(v);
  const gateHtml = g ? `<div class="cw-card cw-gate" data-gate=""><div class="cw-card-title">${icon('verified_user', { size: 18 })} ${escHtml(t('tab.crews.gate_title', { who: g.slot }))}</div>
      <pre class="cw-pre">${escHtml(g.output || '')}</pre>
      <textarea class="input" data-gate-comment="" rows="2" placeholder="${escHtml(t('tab.crews.gate_comment'))}"></textarea>
      <div class="cw-actions"><button type="button" class="btn btn-primary" data-gate-approve="">${icon('check', { size: 16 })} ${escHtml(t('tab.crews.approve'))}</button>
      <button type="button" class="btn" data-gate-reject="">${icon('close', { size: 16 })} ${escHtml(t('tab.crews.reject'))}</button></div></div>` : '';
  const failed = !!v.job && v.job.status === 'failed';
  const doneHtml = M.finished(v) ? `<div class="cw-card cw-report${failed ? ' cw-report--failed' : ''}"><div class="cw-card-title">${icon(failed ? 'error' : 'check_circle', { size: 18 })} ${escHtml(failed ? t('tab.crews.failed') : t('tab.crews.report'))}</div>
      <div class="cw-report-text">${escHtml(failed ? (v.job.error || t('tab.crews.failed')) : (v.job.result || ''))}</div></div>` : '';
  return `<div class="cw-section">${escHtml(t('tab.crews.live'))}</div>
    <div class="cw-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Number(pct)}"><span style="width:${Number(pct)}%"></span></div>
    ${gateHtml}${doneHtml}<div class="cw-run">${rowsHtml}</div>`;
}

function paint() {
  if (!root) return;
  root.innerHTML = S.view === 'edit' && S.draft ? editView() : (S.view === 'gallery' ? galleryView() : listView());
}

function draftOf(c) {
  const n = M.normalizeCrew(c);
  return { id: n.id, name: n.name, description: n.description, project_id: n.project_id, autonomy: n.autonomy, lead: n.lead,
    slots: n.slots, flow: n.flow, max_parallel: n.max_parallel };
}

/** The gallery's data; translations the server is still making arrive on the next reads (a few tries, never blocking the screen). */
function refreshTemplates() {
  clearTimeout(S.tTimer);
  return call(templatesPath()).then(r => { S.templates = r.templates || S.templates; }).catch(() => {}).then(() => {
    if (S.view !== 'gallery' || !root || !root.isConnected) return;
    paint();
    if (S.templates.some(x => x.translating) && S.pollN < 8) { S.pollN += 1; S.tTimer = setTimeout(refreshTemplates, 3000); }
  });
}

async function reload() {
  const [l, m, tp] = await Promise.all([call(''), call('/modes'), call(templatesPath()).catch(() => ({ templates: [] }))]);
  S.crews = (l.crews || []).map(c => ({ ...c, ...M.normalizeCrew(c) }));
  S.modes = m.modes || [];
  S.templates = tp.templates || [];
}

function poll() {
  clearTimeout(S.timer);
  if (!S.job || !root || !root.isConnected) return;
  S.timer = setTimeout(async () => {
    try {
      S.run = await call(`/runs/${encodeURIComponent(S.job)}`);
      const box = root.querySelector('#crew-run');
      if (box) box.innerHTML = runView();
      if (M.finished(S.run)) S.lastRun[S.crewId] = S.run.job.status; else poll();
    } catch { poll(); }
  }, 2000);
}

async function act(fn) {
  S.msg = '';
  try { await fn(); } catch (e) { S.msg = errMessage(e); }
  paint();
}

function onClick(ev) {
  const b = ev.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (d.crewOrig !== undefined) {
    if (S.showOrig.has(d.crewOrig)) S.showOrig.delete(d.crewOrig); else S.showOrig.add(d.crewOrig);
    return paint();
  }
  if (d.crewGallery !== undefined) {
    S.view = 'gallery'; S.msg = ''; S.pollN = 0;
    paint();
    // live from the Hub through the server (cached, with the shipped template as the offline fallback)
    return refreshTemplates();
  }
  if (d.crewNew !== undefined) {
    S.crewId = ''; S.run = null; S.job = ''; S.view = 'edit';
    S.draft = draftOf({ name: '', autonomy: 'classic', lead: { kind: 'chat' }, slots: [M.newSlot([])], flow: { type: 'pipeline', steps: ['member1'] } });
    return paint();
  }
  if (d.crewTemplate !== undefined) {
    const tp = S.templates.find(x => x.id === d.crewTemplate);
    if (!tp) return;
    // the template names Hub agents (`agent_hub`): the person picks the installed agent for each member
    S.crewId = ''; S.run = null; S.job = ''; S.view = 'edit';
    // what runs stays English: the draft takes the original role texts; the translation is only what the person reads
    const o = tp.auto_translated && tp.original ? tp.original : null;
    S.draft = draftOf({ ...tp, lead: { ...tp.lead, agent: '', ...(o ? { role: o.lead_role } : {}) },
      slots: tp.slots.map(s => ({ ...s, agent: '', ...(o ? { role: o.roles[s.id] ?? s.role } : {}) })) });
    return paint();
  }
  if (d.crewEdit) {
    const c = S.crews.find(x => x.id === d.crewEdit);
    S.crewId = d.crewEdit; S.run = null; S.job = ''; S.view = 'edit'; S.draft = draftOf(c);
    return paint();
  }
  if (d.back !== undefined) { S.view = 'list'; S.msg = ''; clearTimeout(S.timer); clearTimeout(S.tTimer); return paint(); }
  if (d.add !== undefined) { S.draft.slots.push(M.newSlot(S.draft.slots)); return paint(); }
  if (d.rm !== undefined) { S.draft = M.removeSlot(S.draft, S.draft.slots[Number(d.rm)].id); return paint(); }
  if (d.save !== undefined) {
    return act(async () => {
      const body = M.toBody(S.draft);
      const r = S.crewId ? await call(`/${encodeURIComponent(S.crewId)}`, { method: 'PATCH', body }) : await call('', { method: 'POST', body });
      S.crewId = r.id;
      await reload();
      S.draft = draftOf(S.crews.find(x => x.id === r.id));
    });
  }
  if (d.confirmAuto !== undefined) {
    return act(async () => { await call(`/${encodeURIComponent(S.crewId)}/confirm-auto`, { method: 'POST', body: {} }); await reload(); });
  }
  if (d.run !== undefined) {
    const goal = (root.querySelector('[data-goal]') || {}).value || '';
    return act(async () => {
      const r = await call(`/${encodeURIComponent(S.crewId)}/runs`, { method: 'POST', body: { goal } });
      S.job = r.job;
      S.run = await call(`/runs/${encodeURIComponent(r.job)}`);
      poll();
    });
  }
  if (d.directSend !== undefined) {
    const box = [...root.querySelectorAll('[data-direct]')].find(x => x.dataset.direct === d.directSend);
    const text = box ? box.value.trim() : '';
    if (!text) return;
    return act(async () => {
      await call(`/runs/${encodeURIComponent(S.job)}/members/${encodeURIComponent(d.directSend)}/message`, { method: 'POST', body: { text } });
      S.run = await call(`/runs/${encodeURIComponent(S.job)}`);
    });
  }
  if (d.gateApprove !== undefined || d.gateReject !== undefined) {
    const comment = (root.querySelector('[data-gate-comment]') || {}).value || '';
    const g = M.gateOf(S.run);
    if (!g) return;
    // the answer names the member and the moment its gate opened, as the run view showed them (a stale answer decides nothing)
    return act(async () => {
      await call(`/runs/${encodeURIComponent(S.job)}/gate`, { method: 'POST', body: { slot: g.slot, since: g.since, decision: d.gateApprove !== undefined ? 'approve' : 'reject', comment } });
      S.run = await call(`/runs/${encodeURIComponent(S.job)}`);
      poll();
    });
  }
}

function onChange(ev) {
  const el = ev.target;
  if (!S.draft) return;
  const row = el.closest('[data-slot]');
  const val = el.type === 'checkbox' ? el.checked : el.value;
  if (el.dataset.d) S.draft[el.dataset.d] = el.dataset.d === 'max_parallel' ? Number(val) || 2 : val;
  else if (el.dataset.lead) S.draft.lead[el.dataset.lead] = val;
  else if (el.dataset.flow) S.draft.flow[el.dataset.flow] = val;
  else if (el.dataset.step) {
    const st = new Set(S.draft.flow.steps);
    if (el.checked) st.add(el.dataset.step); else st.delete(el.dataset.step);
    S.draft.flow.steps = S.draft.slots.map(s => s.id).filter(id => st.has(id));       // the members' order is the flow's order
  } else if (row && el.dataset.f) {
    const s = S.draft.slots[Number(row.dataset.slot)];
    const old = s.id;
    s[el.dataset.f] = val;
    if (el.dataset.f === 'id') S.draft.flow.steps = S.draft.flow.steps.map(x => (x === old ? String(val) : x));
  } else return;
  if (el.dataset.step || ['id', 'kind', 'autonomy', 'flow', 'human_gate', 'consent'].some(k => el.dataset.f === k || el.dataset.d === k || el.dataset.flow === k)) paint();
}

export async function init(el) {
  root = el;
  el.onclick = onClick;
  el.onchange = onChange;
  el.innerHTML = spinner();
  try {
    await reload();
    S.view = 'list';
    paint();
  } catch (e) {
    el.innerHTML = M.isOff(e) ? empty(t('tab.crews.off')) : `<div class="settings-note settings-err">${escHtml(t('tab.crews.error', { message: errMessage(e) }))}</div>`;
  }
}
