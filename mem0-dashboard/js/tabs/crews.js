// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Crews (SPEC §854): teams of agents. List, editor (members, agent, model, where it runs, autonomy, human gate), run with the
 * live state of each member and the human gate. Everything is a view of `/v1/crews`; the server decides every rule. Off unless
 * the server has CREWS on: the menu does not list the section then (js/app.js probes it).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, spinner, empty, agoText } from '../ui.js';
import { t } from '../i18n.js';
import * as M from './crews-model.js';

let root;
let S = { crews: [], modes: [], templates: [], view: 'list', draft: null, crewId: '', run: null, job: '', timer: null, msg: '' };

const call = (path, opts = {}) => assist('/v1/crews' + path, { space: false, ...opts });

/** One GET, shared by the section and the menu probe. */
export async function probe() {
  return call('/templates');
}

const opt = (v, label, cur) => `<option value="${escHtml(v)}"${v === cur ? ' selected' : ''}>${escHtml(label)}</option>`;
const levelLabel = l => t(`tab.crews.level.${l}`);

function agentSelect(cur, group, key) {
  const rowsHtml = S.modes.map(m => opt(m.id, `${m.name} · ${t(`tab.crews.runs_on.${m.runs_on}`)}`, cur)).join('');
  return `<select class="input" data-${escHtml(group)}="${escHtml(key)}"><option value="">${escHtml(t('tab.crews.pick_agent'))}</option>${rowsHtml}</select>`;
}

function listView() {
  let h = `<div class="settings-section"><div class="settings-title">${escHtml(t('crews.name'))}</div>
    <div class="settings-note">${escHtml(t('tab.crews.intro'))}</div>`;
  if (!S.crews.length) h += empty(t('tab.crews.empty'));
  for (const c of S.crews) {
    const n = c.slots.length;
    h += `<div class="settings-row settings-row--center">
      <span class="settings-val"><div>${escHtml(c.name)}</div>
      <div class="settings-note">${escHtml(t('tab.crews.summary', { n, flow: t(`tab.crews.flow.${c.flow.type}`), level: levelLabel(c.autonomy) }))}</div></span>
      <button type="button" class="btn btn-sm" data-crew-edit="${escHtml(c.id)}">${escHtml(t('tab.crews.open'))}</button></div>`;
  }
  h += `<div class="settings-row"><button type="button" class="btn" data-crew-new="">${escHtml(t('tab.crews.new'))}</button>
    ${S.templates.length ? `<button type="button" class="btn" data-crew-template="coding">${escHtml(t('tab.crews.from_template'))}</button>` : ''}</div>`;
  return h + '</div>';
}

function memberRow(s, i) {
  const remoteHtml = s.kind === 'remote'
    ? `<label class="settings-note">${escHtml(t('tab.crews.machine'))} <input class="input" data-f="machine" value="${escHtml(s.machine)}" placeholder="m_…"></label>
       <label class="settings-note"><input type="checkbox" data-f="opt_in"${s.opt_in ? ' checked' : ''}> ${escHtml(t('tab.crews.opt_in'))}</label>` : '';
  const levelOptsHtml = opt('', t('tab.crews.inherit'), s.consent) + M.LEVELS.map(l => opt(l, levelLabel(l), s.consent)).join('');
  const levelHtml = s.kind === 'chat' ? '' : `<label class="settings-note">${escHtml(t('tab.crews.autonomy'))}
      <select class="input" data-f="consent">${levelOptsHtml}</select></label>`;
  const waitsHtml = M.gated(S.draft, s)
    ? `<div class="settings-note">${escHtml(t('tab.crews.waits'))}</div>`
    : (s.kind === 'chat' ? `<div class="settings-note">${escHtml(t('tab.crews.chat_free'))}</div>` : '');
  const kindOptsHtml = M.KINDS.map(k => opt(k, t(`tab.crews.kind.${k}`), s.kind)).join('');
  const agentHtml = agentSelect(s.agent, 'f', 'agent');
  const idx = Number(i);
  return `<div class="settings-row" data-slot="${Number(idx)}">
    <span class="settings-val">
      <input class="input" data-f="id" value="${escHtml(s.id)}" maxlength="24" aria-label="${escHtml(t('tab.crews.member_id'))}">
      <select class="input" data-f="kind">${kindOptsHtml}</select>
      ${agentHtml}
      <input class="input" data-f="model" value="${escHtml(s.model)}" placeholder="${escHtml(t('tab.crews.model'))}">
      ${levelHtml}
      ${waitsHtml}
      <label class="settings-note"><input type="checkbox" data-f="human_gate"${s.human_gate ? ' checked' : ''}> ${escHtml(t('tab.crews.human_gate'))}</label>
      <label class="settings-note"><input type="checkbox" data-f="escalate"${s.escalate ? ' checked' : ''}> ${escHtml(t('tab.crews.escalate'))}</label>
      ${remoteHtml}
      <textarea class="input" data-f="role" rows="2" placeholder="${escHtml(t('tab.crews.role'))}">${escHtml(s.role)}</textarea>
    </span>
    <button type="button" class="btn btn-sm" data-rm="${Number(idx)}">${escHtml(t('tab.crews.remove'))}</button></div>`;
}

function editView() {
  const d = S.draft;
  const crew = S.crews.find(c => c.id === S.crewId);
  const probsHtml = M.problems(d).map(k => `<li>${escHtml(t(`tab.crews.err.${k}`))}</li>`).join('');
  const stepsHtml = d.slots.map(s => {
    const on = d.flow.steps.includes(s.id);
    return `<label class="settings-note"><input type="checkbox" data-step="${escHtml(s.id)}"${on ? ' checked' : ''}> ${escHtml(s.id)}</label>`;
  }).join(' ');
  const full = d.slots.length >= M.MAX_SLOTS;
  const ac = crew && crew.autoConfirm;
  const confirmHtml = ac && ac.needed && !ac.confirmed
    ? `<div class="settings-note settings-err">${escHtml(t('tab.crews.confirm_needed'))}
       <button type="button" class="btn btn-sm" data-confirm-auto="">${escHtml(t('tab.crews.confirm_auto'))}</button></div>`
    : (ac && ac.needed ? `<div class="settings-note">${escHtml(t('tab.crews.confirmed', { who: ac.by, when: agoText(ac.at * 1000) }))}</div>` : '');
  const levelOptsHtml = M.LEVELS.map(l => opt(l, levelLabel(l), d.autonomy)).join('');
  const flowOptsHtml = M.FLOWS.map(f => opt(f, t(`tab.crews.flow.${f}`), d.flow.type)).join('');
  const leadAgentHtml = agentSelect(d.lead.agent, 'lead', 'agent');
  const membersHtml = d.slots.map(memberRow).join('');
  const runHtml = S.crewId ? `<div class="settings-title">${escHtml(t('tab.crews.run_title'))}</div>
      <div class="settings-row"><textarea class="input" data-goal="" rows="3" placeholder="${escHtml(t('tab.crews.goal'))}"></textarea>
      <button type="button" class="btn" data-run="">${escHtml(t('tab.crews.run'))}</button></div>` : '';
  const liveHtml = runView();
  return `<div class="settings-section"><div class="settings-title">${escHtml(d.name || t('crews.name'))}</div>
    ${S.msg ? `<div class="settings-note settings-err">${escHtml(S.msg)}</div>` : ''}
    <div class="settings-row"><input class="input" data-d="name" value="${escHtml(d.name)}" placeholder="${escHtml(t('tab.crews.name_ph'))}">
      <label class="settings-note">${escHtml(t('tab.crews.default_autonomy'))}
      <select class="input" data-d="autonomy">${levelOptsHtml}</select></label></div>
    <div class="settings-row"><span class="settings-key">${escHtml(t('tab.crews.lead'))}</span>${leadAgentHtml}
      <input class="input" data-lead="model" value="${escHtml(d.lead.model)}" placeholder="${escHtml(t('tab.crews.model'))}"></div>
    <div class="settings-title">${escHtml(t('tab.crews.members'))}</div>
    ${membersHtml}
    <div class="settings-row"><button type="button" class="btn btn-sm" data-add=""${full ? ' disabled' : ''}>${escHtml(t('tab.crews.add_member'))}</button></div>
    <div class="settings-title">${escHtml(t('tab.crews.flow_title'))}</div>
    <div class="settings-row"><select class="input" data-flow="type">${flowOptsHtml}</select>
      <label class="settings-note">${escHtml(t('tab.crews.parallel'))} <input class="input" type="number" min="1" max="4" data-d="max_parallel" value="${Number(d.max_parallel)}"></label></div>
    <div class="settings-row"><span class="settings-note">${escHtml(t('tab.crews.steps'))}</span> ${stepsHtml}</div>
    ${probsHtml ? `<ul class="settings-note settings-err">${probsHtml}</ul>` : ''}
    ${confirmHtml}
    <div class="settings-row"><button type="button" class="btn" data-save=""${probsHtml ? ' disabled' : ''}>${escHtml(t('tab.crews.save'))}</button>
      <button type="button" class="btn" data-back="">${escHtml(t('tab.crews.back'))}</button></div>
    ${runHtml}
    <div id="crew-run">${liveHtml}</div></div>`;
}

function runView() {
  const v = S.run;
  if (!v) return '';
  const crew = M.normalizeCrew(S.crews.find(c => c.id === S.crewId));
  const direct = M.directOf(v);
  const rowsHtml = M.runRows(crew, v).map(r => {
    const mine = direct.filter(d => d.slot === r.id).map(d => `<div class="settings-note">${escHtml(t('tab.crews.you'))}: ${escHtml(d.text)}</div><div class="settings-note">${escHtml(d.reply || '')}</div>`).join('');
    const chat = r.id === 'lead' || (crew.slots.find(s => s.id === r.id) || {}).kind === 'chat';
    const boxHtml = chat && r.id !== 'lead' ? `<details><summary>${escHtml(t('tab.crews.message_member'))}</summary>
      <textarea class="input" data-direct="${escHtml(r.id)}" rows="2" placeholder="${escHtml(t('tab.crews.direct_ph'))}"></textarea>
      <button type="button" class="btn btn-sm" data-direct-send="${escHtml(r.id)}">${escHtml(t('tab.crews.send'))}</button></details>` : '';
    return `<div class="settings-row settings-row--center" data-state="${escHtml(r.state)}">
    <span class="settings-key settings-key--auto">${escHtml(r.id)}</span>
    <span class="settings-val"><div class="settings-note">${escHtml(t(`tab.crews.state.${r.state}`))}${r.steps ? ' · ' + escHtml(t('tab.crews.steps_n', { n: r.steps })) : ''}</div>
      ${r.text ? `<details><summary>${escHtml(t('tab.crews.output'))}</summary><pre class="settings-note">${escHtml(r.text)}</pre></details>` : ''}${mine}${boxHtml}</span></div>`;
  }).join('');
  const g = M.gateOf(v);
  const gateHtml = g ? `<div class="settings-section" data-gate=""><div class="settings-title">${escHtml(t('tab.crews.gate_title', { who: g.slot }))}</div>
      <pre class="settings-note">${escHtml(g.output || '')}</pre>
      <textarea class="input" data-gate-comment="" rows="2" placeholder="${escHtml(t('tab.crews.gate_comment'))}"></textarea>
      <button type="button" class="btn" data-gate-approve="">${escHtml(t('tab.crews.approve'))}</button>
      <button type="button" class="btn" data-gate-reject="">${escHtml(t('tab.crews.reject'))}</button></div>` : '';
  const failed = !!v.job && v.job.status === 'failed';
  const doneHtml = M.finished(v) ? `<div class="settings-note${failed ? ' settings-err' : ''}">${escHtml(failed ? (v.job.error || t('tab.crews.failed')) : (v.job.result || ''))}</div>` : '';
  return `<div class="settings-title">${escHtml(t('tab.crews.live'))}</div>${rowsHtml}${gateHtml}${doneHtml}`;
}

function paint() {
  if (!root) return;
  root.innerHTML = S.view === 'edit' && S.draft ? editView() : listView();
}

function draftOf(c) {
  const n = M.normalizeCrew(c);
  return { id: n.id, name: n.name, description: n.description, project_id: n.project_id, autonomy: n.autonomy, lead: n.lead,
    slots: n.slots, flow: n.flow, max_parallel: n.max_parallel };
}

async function reload() {
  const [l, m, tp] = await Promise.all([call(''), call('/modes'), call('/templates').catch(() => ({ templates: [] }))]);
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
      if (!M.finished(S.run)) poll();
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
    S.draft = draftOf({ ...tp, lead: { ...tp.lead, agent: '' }, slots: tp.slots.map(s => ({ ...s, agent: '' })) });
    return paint();
  }
  if (d.crewEdit) {
    const c = S.crews.find(x => x.id === d.crewEdit);
    S.crewId = d.crewEdit; S.run = null; S.job = ''; S.view = 'edit'; S.draft = draftOf(c);
    return paint();
  }
  if (d.back !== undefined) { S.view = 'list'; S.msg = ''; clearTimeout(S.timer); return paint(); }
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
  if (['kind', 'autonomy', 'flow', 'human_gate', 'consent'].some(k => el.dataset.f === k || el.dataset.d === k || el.dataset.flow === k)) paint();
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
