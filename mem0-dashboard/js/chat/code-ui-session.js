// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Code page: one session, headline, model chips and mode switch.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import { mountCodeFiles } from './code-files-ui.js';
import { sourceOf as filesSource } from './code-files.js';
import * as C from './code.js';
import { costPerMtok, modelLocation, fmtMoney, priceLine } from './models.js';
import { menuHtml } from './model-menu.js';
import * as Ring from './context-ring.js';
import { M, alive, cfg, embed, escHtml, host, lang, stream, t } from './code-ui-state.js';
import { loadDiff, renderActivity, renderChanges, renderComposerState, renderLive, renderTerminal } from './code-ui-live.js';
import { embedTabsHtml, isOpen, listen, repaint } from './code-ui-open.js';
import { CODE_MODE_HELP, CODE_MODE_TITLE, modeChip, paidChip, planChip, prChipHtml, queueText, statusChip, workChips } from './code-ui-home.js';
import { renderPlan } from './code-ui-plan.js';
import { reasoningOptionsHtml } from './code-ui-new.js';
import { act } from './code-ui-events.js';

export function renderSession() {
  if (embed) { renderHeadline(); renderCodeModeChip(); renderLive(); renderTerminal(); repaint(); return; }
  const o = M.open;
  const s = o.session;
  const wide = host.clientWidth >= 1100;
  const draft = host.querySelector('.code-composer textarea')?.value || '';
  const planned = hasPlanTab(o);
  if (!planned && o.tab === 'plan') o.tab = 'activity';
  // wide: the right column shows the plan of a Plan/Task session unless the person picked «Modifiche»
  if (!o.sideUser) o.side = planned ? 'plan' : 'changes';
  else if (!planned && o.side === 'plan') o.side = 'changes';
  const tabBtn = (k, label) => `<button type="button" role="tab" data-code-tab="${escHtml(k)}">${escHtml(t(label))}</button>`;
  // SPEC §147: «File», the session's workspace read-only, next to «Modifiche»
  const tabs = wide
    ? '<div class="code-tabs code-tabs--side" role="tablist">' + (planned ? tabBtn('plan', 'tab.chat.code.tab.plan') : '')
      + tabBtn('changes', 'tab.chat.code.tab.changes') + tabBtn('files', 'tab.chat.code.tab.files') + '</div>'
    : '<div class="code-tabs" role="tablist">' + tabBtn('activity', 'tab.chat.code.tab.activity')
      + (planned ? tabBtn('plan', 'tab.chat.code.tab.plan') : '') + tabBtn('changes', 'tab.chat.code.tab.changes')
      + tabBtn('files', 'tab.chat.code.tab.files') + '</div>';
  host.innerHTML = cfg.pageHead(s.title || s.path || t('tab.chat.nav.code'),
    `<button type="button" class="btn chat-page-btn" data-code-act="home">${escHtml(t('tab.chat.code.all_sessions'))}</button>`
    // SPEC §85: the session of a ticket leads back to it
    + (s.space_id && s.ticket_id ? `<button type="button" class="btn chat-page-btn" data-code-act="ticket">${escHtml(t('tab.chat.code.ticket'))}</button>` : '')
    + (s.space_id && s.can_manage ? `<button type="button" class="btn chat-page-btn" data-code-act="visibility">${escHtml(
      t(s.visibility === 'private' ? 'tab.chat.space.make_shared' : 'tab.chat.space.make_private'))}</button>` : '')
    + (!s.space_id || s.can_manage ? `<button type="button" class="btn chat-page-btn" data-code-act="delete">${escHtml(t('tab.chat.code.delete'))}</button>` : ''))
    + (s.space_id ? '<p class="code-muted">' + workChips(s) + '</p>' : '')
    + '<div class="code-headline"></div>'
    + tabs
    // `data-pane`, never `data-tab`: app.js turns a click inside any [data-tab] into a page switch
    + `<div class="code-sess${wide ? ' code-sess--wide' : ''}" data-pane="${escHtml(o.tab)}" data-side="${escHtml(o.side)}">
        <div class="code-pane code-pane--activity"><div class="code-log" role="log" aria-live="polite"></div>
          <div class="code-live" hidden></div>
          <div class="code-term"></div>
          <p class="code-callout code-ready" role="status" hidden></p>
          <p class="code-callout code-callout--warn code-paused" role="status" hidden></p>
          <div class="code-modechip-menu-host"></div>
          <form class="code-composer" data-code-form="message" autocomplete="off">
            <button type="button" class="code-modechip" data-code-act="codemode-menu" aria-haspopup="menu" aria-expanded="false"></button>
            <textarea name="text" rows="1" aria-label="${escHtml(t('tab.chat.code.message_hint'))}"></textarea>
            <button type="button" class="btn" data-code-act="resume" hidden>${escHtml(t('tab.chat.code.resume'))}</button>
            <button type="button" class="btn code-stop" data-code-act="abort" hidden>${escHtml(t('tab.chat.code.stop'))}</button>
            <button type="submit" class="btn btn--primary">${escHtml(t('tab.chat.send'))}</button>
          </form></div>
        <div class="code-pane code-pane--changes"></div><div class="code-pane code-pane--plan"></div>
        <div class="code-pane code-pane--files"></div></div>`;
  const ta = host.querySelector('.code-composer textarea');
  if (ta && draft) ta.value = draft;
  if (wide && !o.diff && o.side === 'changes') loadDiff();
  renderHeadline(); renderCodeModeChip(); renderActivity(); renderComposerState(); renderChanges(); renderPlan(); renderLive();
  if ((wide ? o.side : o.tab) === 'files') renderFiles();
}

/** «File»: the session's workspace, read-only (SPEC §147); mounted when shown. */
export function renderFiles() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--files');
  if (!el) return;
  const s = M.open.session;
  mountCodeFiles(el, filesSource({ session: s.id, space: s.space_id }), { rootName: s.path || s.title || '' });
}

// ── code mode chip in the composer (§25.16) ─────────────────────────────────

export function renderCodeModeChip() {
  if (!alive() || !M.open) return;
  const o = M.open;
  const chip = host.querySelector('.code-modechip');
  const menu = host.querySelector('.code-modechip-menu-host');
  if (!chip || !menu) return;
  const cm = C.codeModeOf(o.session, o.live);
  const label = t(CODE_MODE_TITLE[cm] || 'tab.chat.code.mode.classic');
  chip.className = `code-modechip code-modechip--${cm}`;
  chip.title = t('tab.chat.code.modechip.hint');
  chip.setAttribute('aria-expanded', String(!!o.codeModeMenu));
  chip.setAttribute('aria-label', `${t('tab.chat.code.modechip.label')}: ${label}`);
  chip.textContent = label;
  if (!o.codeModeMenu) { menu.innerHTML = ''; return; }
  const options = C.codeModeOptions(o.session);
  menu.innerHTML = `<div class="code-modemenu" role="menu" aria-label="${escHtml(t('tab.chat.code.modechip.label'))}">`
    + options.map(m => `<button type="button" role="menuitemradio" aria-checked="${String(m === cm)}" class="code-modemenu-item" data-code-act="codemode-set" data-codemode="${escHtml(m)}">`
      + `<strong>${escHtml(t(CODE_MODE_TITLE[m]))}</strong><small>${escHtml(t(CODE_MODE_HELP[m]))}</small></button>`).join('')
    + '</div>';
}

// ── model + reasoning chips in the composer (SPEC §125) ──────────────────────

/** The model choices of the in-session chips (once per space; the new-session form refreshes them). */
export async function loadCodeModels(id) {
  if (M.codeModels) { renderModelChips(); return; }
  try { M.codeModels = await cfg.assist('/v1/code/models'); } catch { return; /* no chips: the header still says the model */ }
  if (isOpen(id)) renderModelChips();
}

/**
 * Next to the composer's chips: «Qwen 3.8 27B · Server» and «Ragiona · Alto»,
 * enabled only between prompts. Embedded, the chat's composer is redrawn on
 * every render: the chips are put back after its permission chip each time.
 */
export function renderModelChips() {
  if (!alive() || !M.open || !host) return;
  const o = M.open;
  const anchor = embed ? host.querySelector('.chat-composer .code-permchip') : host.querySelector('.code-composer .code-modechip');
  host.querySelectorAll('.code-modelchips').forEach(x => x.remove());
  const choices = C.codeModelChoices(M.codeModels, 'executor');
  const cur = C.sessionChoice(o.session, M.codeModels);
  if (!anchor || !choices.length || !cur || o.loading) return;
  let list = choices;
  if (!list.some(m => m.id === cur.model)) {
    // a model no longer offered (or not of this role): shown, not pickable
    const info = o.session.model_info || {};
    list = [{ id: cur.model, label: info.label || cur.model, location: modelLocation(info.cloud === true, info.paid === true), available: false, caps: null }].concat(list);
  }
  const ch = list.find(m => m.id === cur.model);
  const off = !C.canChangeModel(o.session, o.live) || !!o.busy;
  const title = off ? t('tab.chat.code.model_idle_only') : t('tab.chat.models.label');
  const reasonHtml = reasoningOptionsHtml(ch, cur.reasoning);
  const thinking = C.reasoningOf(ch, cur.reasoning) !== 'off';
  const span = document.createElement('span');
  span.className = 'code-modelchips';
  // SPEC §197: the model's own name and a coloured tag of where it runs, not a yellow «paid» select
  span.innerHTML = menuHtml({
    attr: 'code-model', current: cur.model, disabled: off, label: t('tab.chat.models.label'), title, t, escHtml,
    options: list.map(m => ({ key: m.id, label: m.label, location: m.location, available: m.available,
      price: priceLine(m, lang(), t) })),
  })
    + (reasonHtml ? `<select class="chat-model-pick chat-reason-pick${thinking ? ' chat-reason-pick--on' : ''}" data-code-reason-pick
      aria-label="${escHtml(t('tab.chat.reason_select.label'))}" title="${escHtml(title)}"${off ? ' disabled' : ''}>${reasonHtml}</select>` : '');
  span.insertAdjacentHTML('beforeend', advisorPickHtml(o, choices));
  anchor.insertAdjacentElement('afterend', span);
}

/**
 * SPEC §193: the advisor — a stronger API model the agent can consult for a second opinion (Pi's advisor tool),
 * switched on and off by the person, any time, for this session; it applies from the next message. Offered only
 * with an API model of the person's own to pick.
 */
function advisorPickHtml(o, choices) {
  const apis = (choices || []).filter(m => m.paid && m.available);
  if (!apis.length) return '';
  const adv = o.session.advisor || {};
  const cur = adv.enabled ? adv.model : '';
  const closed = ['finished', 'discarded'].includes(o.session.status);
  return menuHtml({
    attr: 'code-advisor', current: cur || '', disabled: closed, label: t('tab.chat.code.advisor.label'),
    title: t('tab.chat.code.advisor.hint'), t, escHtml,
    options: [{ key: '', label: t('tab.chat.code.advisor.off'), location: null, available: true }]
      .concat(apis.map(m => ({ key: m.id, label: m.label, button: `${t('tab.chat.code.advisor.label')}: ${m.label}`,
        location: m.location, available: true }))),
  });
}

/** A pick of the advisor: `POST …/advisor` (an API model is confirmed first; it applies from the next message). */
export function changeAdvisor(el) {
  const o = M.open;
  if (!o) return;
  const model = el.value;
  const ch = C.codeModelChoices(M.codeModels, 'executor').find(m => m.id === model);
  if (model && ch) {
    const c = costPerMtok(ch.cost, lang());
    const msg = [t('tab.chat.code.advisor.confirm', { model: ch.label }), ch.costNote || t('tab.chat.code.paid_note'),
      c ? t('tab.chat.code.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
    if (!window.confirm(msg)) { renderModelChips(); return; }
  }
  act('advisor', async id => {
    let r;
    try {
      r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/advisor`,
        { body: model ? { enabled: true, model } : { enabled: false } });
    } finally { if (isOpen(id)) renderModelChips(); }
    if (!isOpen(id) || !r || typeof r !== 'object') return;
    M.open.session = { ...M.open.session, advisor: r, ...(r.enabled ? { paid: true } : {}) };
    M.sessions = M.sessions.map(x => (x.id === id ? M.open.session : x));
    renderModelChips(); renderHeadline();
    cfg.toast(t(r.enabled ? 'tab.chat.code.advisor.on_next' : 'tab.chat.code.advisor.off_next'));
  });
}

/** A pick in the chips: `POST …/model` between prompts (a paid model is confirmed first). */
export function changeModel(el) {
  const o = M.open;
  const cur = C.sessionChoice(o.session, M.codeModels);
  const choices = C.codeModelChoices(M.codeModels, 'executor');
  if (!cur || !C.canChangeModel(o.session, o.live) || o.busy) { renderModelChips(); return; }
  const isModel = el.dataset.codeModelPick !== undefined;
  const model = isModel ? el.value : cur.model;
  const ch = choices.find(m => m.id === model);
  const reasoning = isModel ? C.startOption(ch) : C.reasoningOf(ch, el.value);
  const body = C.modelChangeBody(cur, model, reasoning);
  if (!body) return;
  if (body.model && ch && ch.paid) {
    const c = costPerMtok(ch.cost, lang());
    const msg = [t('tab.chat.code.model_paid_confirm', { model: ch.label }), ch.costNote || t('tab.chat.code.paid_note'),
      c ? t('tab.chat.code.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
    if (!window.confirm(msg)) { renderModelChips(); return; }
  }
  act('model', async id => {
    let r;
    try {
      r = await cfg.assist(C.modelChangePath(id), { body });
    } catch (e) {
      // 409 while the session works: say it in this action's words; the chips go back to the session's model
      if (e && e.code === 'session.busy') { cfg.toast(t('tab.chat.code.err.model_busy')); return; }
      throw e;
    } finally { if (isOpen(id)) renderModelChips(); }
    if (!isOpen(id) || !r || typeof r !== 'object') return;
    const { changed, ...s } = r;
    if (s.id === id) {
      M.open.session = { ...M.open.session, ...s };
      M.sessions = M.sessions.map(x => (x.id === id ? M.open.session : x));
    }
    renderHeadline(); renderModelChips(); repaint();
  });
}

/** The person switches the code mode; it applies from the agent's next action. */
export function switchCodeMode(target) {
  const o = M.open;
  if (!o) return;
  const from = C.codeModeOf(o.session, o.live);
  o.codeModeMenu = false; renderCodeModeChip();
  if (target === from) return;
  let confirmed = false;
  if (C.modeNeedsConfirm(from, target)) {
    const msg = t(`tab.chat.code.mode.switch_confirm.${target}`);
    if (!window.confirm(msg)) return;
    confirmed = true;
  }
  const body = C.modeSwitchBody(target, { confirmed });
  if (!body) return;
  act('codemode', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/mode`, { body });
    if (!isOpen(id)) return;
    const cm = (r && r.code_mode) || target;
    if (r && r.full_auto && r.full_auto.status === 'approval_pending') {
      cfg.toast(t('tab.chat.code.mode.full_auto_pending'));
    }
    M.open.live = { ...M.open.live, codeMode: cm };
    M.open.session = { ...M.open.session, code_mode: cm,
      ...(r && Array.isArray(r.code_modes) ? { code_modes: r.code_modes } : {}),
      ...(r && r.session_mode ? { session_mode: r.session_mode } : {}) };
    renderCodeModeChip(); renderHeadline();
  });
}

/** The session has (or will have) a plan: plan mode, or a plan object. */
export const hasPlanTab = o => C.codeModeOf(o.session, o.live) === 'plan' || !!C.planOf(o.session, o.live);

export function renderHeadline() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-headline');
  if (!el) return;
  const o = M.open;
  const s = o.session;
  const st = C.effectiveStatus(s, o.live);
  const meta = [s.path, s.branch, C.sessionModelText(s, 'executor', t)].filter(Boolean).join(' · ');
  const q = C.queueView(s, o.live);
  const b = C.isActive(s, o.live) ? C.budgetView(s, o.live) : null;
  const cost = C.costText(s, lang());
  const ctx = C.contextParts(o.live.context || s.memory).map(x => t(x.key, x.params));
  const sm = C.codeModeOf(s, o.live);
  const plan = C.planOf(s, o.live);
  const av = C.AUTO_MODES.has(sm) ? C.autoView(s, o.live) : null;
  const pr = C.prChip(s);
  el.innerHTML = statusChip(st) + modeChip(sm, false)
    + (plan && plan.state ? planChip(plan.state) : '')
    + prChipHtml(pr)
    // SPEC §97: «Mergia» (a phone approval follows) and «+1 h», next to the PR / the Auto caps
    + (C.canMerge(s) ? `<button type="button" class="code-modebtn" data-code-act="merge">${escHtml(t('tab.chat.code.merge'))}</button>` : '')
    + (C.canExtend(s, o.live) && !C.CLOSED.has(st) ? `<button type="button" class="code-modebtn" data-code-act="extend" title="${escHtml(
      t('tab.chat.code.extend_hint'))}">${escHtml(t('tab.chat.code.extend'))}</button>` : '')
    + (av ? `<span class="${escHtml(av.pct >= 90 ? 'code-autocaps code-autocaps--over' : 'code-autocaps')}" title="${escHtml(t('tab.chat.code.auto.caps_hint'))}">${escHtml(
      t('tab.chat.code.auto.caps', { calls: av.calls, max_calls: av.maxCalls, min: av.min, max_min: av.maxMin,
        failures: av.failures, max_failures: av.maxFailures }))}`
      + (av.approved ? ` · ${escHtml(t('tab.chat.code.auto.approved', { n: av.approved }))}` : '') + '</span>' : '')
    + (s.paid ? paidChip() : '') + `<span class="code-mono code-muted">${escHtml(meta)}</span>`
    + (q ? `<span class="code-muted">${escHtml(queueText(q))}</span>` : '')
    + (C.isActive(s, o.live) && !o.connected && !o.loading ? `<span class="code-warn">${escHtml(t('tab.chat.code.reconnecting'))}</span>` : '')
    + (ctx.length ? `<span class="code-chip code-chip--idle" title="${escHtml(t('tab.chat.code.context.hint'))}">${escHtml(t('tab.chat.code.context.label', { what: ctx.join(' · ') }))}</span>` : '')
    + (cost ? `<span class="code-muted code-cost" title="${escHtml(t('tab.chat.code.cost_hint'))}">${escHtml(cost)}</span>` : '')
    + (b ? `<span class="code-budget" title="${escHtml(t('tab.chat.code.budget_hint'))}"><span class="code-bar${escHtml(b.pct >= 90 ? ' code-bar--over' : '')}" role="meter" aria-valuemin="0" aria-valuemax="100"
        aria-valuenow="${escHtml(String(b.pct))}" aria-label="${escHtml(t('tab.chat.code.budget_hint'))}"><span style="width:${escHtml(String(b.pct))}%"></span></span>`
        + `<span class="code-muted code-usage">${escHtml(b.text)}</span></span>`
      : o.live.usage ? `<span class="code-muted code-usage">${escHtml(t('tab.chat.code.usage', { n: o.live.usage.llm_calls }))}</span>` : '')
    + ctxRingHtml(o, st)
    + (embed ? embedTabsHtml(o) : '');
  if (embed) return;
  const wideNow = !!host.querySelector('.code-sess--wide');
  host.querySelectorAll('[data-code-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.codeTab === (wideNow ? o.side : o.tab))));
  const tabs = host.querySelector('[data-code-tab="changes"]');
  const n = Object.keys(o.live.files).length;
  if (tabs) tabs.textContent = n ? t('tab.chat.code.tab.changes_n', { n }) : t('tab.chat.code.tab.changes');
}

/** The context ring + its popover (SPEC: «Compatta ora» only between runs). */
function ctxRingHtml(o, st) {
  const v = Ring.ringView(C.contextUsage(o.session, o.live));
  if (!v) return '';
  const closed = C.CLOSED.has(st) || st === 'pending_approval' || st === 'error';
  const compacting = C.compacting(o.live) || o.busy === 'compact';
  const cost = o.session.cost;
  const spend = cost && cost.amount > 0 ? t('tab.chat.models.total', { amount: '≈ ' + fmtMoney(cost.amount, cost.currency, lang()) }) : '';
  const pop = o.ctxOpen ? Ring.popoverHtml(v, { escHtml, t, spend, compact: closed ? null : {
    act: { 'data-code-act': 'compact' }, busy: compacting, disabled: C.isActive(o.session, o.live) || !!o.busy } }) : '';
  return '<span class="code-ctx">' + (spend ? '<span class="code-ctx-cost">' + escHtml(spend) + '</span>' : '')
    + Ring.ringHtml(v, { escHtml, t, act: { 'data-code-act': 'ctx-ring' }, open: o.ctxOpen })
    + pop + '</span>';
}

/** «Revoca internet» (SPEC §138.2): the exfiltration guard is back at once. */
export function revokeNet() {
  act('net', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/net-access`, { body: { enable: false } });
    if (M.open && r && r.net_access) M.open.session = { ...M.open.session, net_access: r.net_access };
    if (M.open) M.open.live = { ...M.open.live, netAccess: null };
    cfg.toast(t('tab.chat.ctx.net_revoked'));
  }).then(() => { if (M.open) renderActivity(); });
}

export function compactNow() {
  act('compact', async id => {
    renderHeadline();
    await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/compact`, { body: {} });
    cfg.toast(t('tab.chat.ctx.compact_started'));
    if (!stream) listen(id);
  }).then(() => { if (M.open) renderHeadline(); });
}
