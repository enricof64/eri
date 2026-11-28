/**
 * Message rendering of the Chat page: bubbles, outcome chips, cost, reasoning and model pickers, step timeline (SPEC §23), sources and the streaming bubble.
 */
import { t, lang, d as fmtDate } from '../../i18n.js';
import { escHtml, toast, modal, icon, orb } from '../../ui.js';
import { BASE } from '../client.js';
import { renderMarkdown } from '../markdown.js';
import { canReport } from '../feedback.js';
import { messageRefs } from '../artifacts.js';
import { cardPending, sig as htmlSig } from '../inline-cards.js';
import * as pf from '../project-folders-ui.js';
import { reasoningText } from '../code.js';
import { firstNextcloud } from '../project-folders.js';
import * as appr from '../approvals.js';
import { groupBadge } from '../outcome-badge.js';
import * as pl from '../progress.js';
import { progressListHtml } from '../progress-ui.js';
import * as attUi from '../attachment-viewer.js';
import {
  groupSteps, thoughtSeconds, fmtMs, prettyTool, sharedFileUrl, fmtBytes, nowLine, fmtTurn, timelineModel,
} from '../steps.js';
import { linkCitations, sourceList, lastLine, sourceDocHtml, pdfPageUrl } from '../citations.js';
import { compactionLine } from '../context-ring.js';
import * as RS from '../reasoning.js';
import { menuHtml } from '../model-menu.js';
import { pickOption, paidCost, costPerMtok, fmtMoney, priceLine } from '../models.js';
import * as RP from '../reply.js';
import { chatFolders } from './actions.js';
import { agentAvatar, askCardHtml, mailCardSlotHtml, startersHtml, timerCardsHtml } from './cards.js';
import {
  alive, art, assist, currentAgent, errorText, projectById, reasonCaps, reasonOption, root, S, speakerName,
  viewSpaceId,
} from './core.js';
import { openConversation } from './data.js';
import { codeView, renderComposer, renderMain } from './main.js';
import { displayContent } from './render.js';
import { replyNames } from './turns.js';

const attachmentsHtml = list => attUi.attachmentsHtml(list);   // SPEC §313: thumbnails + the viewer

function branchHtml(m) {
  if (!m.siblings || m.siblings.ids.length < 2) return '';
  const i = m.siblings.index, nIds = m.siblings.ids.length;
  const atFirst = i <= 0, atLast = i >= nIds - 1;
  return `<span class="chat-branch" role="group" aria-label="${escHtml(t('tab.chat.branches'))}">
    <button type="button" class="chat-icon" data-branch="-1" data-msg="${escHtml(m.id)}"${atFirst ? ' disabled' : ''}
      aria-label="${escHtml(t('tab.chat.branch_prev'))}">‹</button>
    <span class="chat-branch-n">${escHtml(String(i + 1))}/${escHtml(String(nIds))}</span>
    <button type="button" class="chat-icon" data-branch="1" data-msg="${escHtml(m.id)}"${atLast ? ' disabled' : ''}
      aria-label="${escHtml(t('tab.chat.branch_next'))}">›</button></span>`;
}

export function mdLabels() { return { copy: t('common.copy') }; }

/**
 * SPEC §153.1: the entry the server writes when a background job finished
 * («[Lavoro in background finito] …», answered by the continuation turn) is
 * a compact system chip, not a bubble of the person.
 */
function backgroundChipHtml(m) {
  const title = String(m.event?.title || '').trim();
  const label = title ? t('tab.chat.bg_done.title', { title }) : t('tab.chat.bg_done.label');
  return `<div class="chat-sys-chip" role="note" data-id="${escHtml(m.id)}">`
    + `<span class="chat-sys-chip-ico" aria-hidden="true">${icon('task_alt', { size: 15 })}</span>`
    + `<span class="chat-sys-chip-text">${escHtml(label)}</span>`
    + (m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : '')
    + '</div>';
}

/**
 * SPEC §26.5: once an approval has a final outcome, its card leaves the chat's
 * fixed area (`appr.pinned`, used when storing `S.approvals`) and the
 * conversation keeps this compact chip instead, at the point it happened —
 * not a stack of resolved cards under the answer.
 * §26.7: a debounced batch (several approvals settled together) is ONE
 * history entry; `m.approvals` lists every outcome, `m.event` is always the
 * first one (also the only one on an older server, or a silent note).
 */
function approvalOutcomeChipHtml(m) {
  const list = appr.outcomeEvents(m);
  if (!list.length) return approvalOutcomeChipLine(null, m);
  // SPEC §312.4: ONE grouped outcome for a batch («12 done, 2 failed»), failures first,
  // per-item rows under the expander; a single outcome is a compact row.
  if (list.length >= 2) return approvalOutcomeGroupHtml(list, m);
  const row = appr.outcomeRow(list[0]);
  return row.fields.length || row.tech || row.progress || row.check ? approvalOutcomeRowHtml(row, m) : approvalOutcomeChipLine(list[0], m);
}

function outcomeStatusLabel(status) { return t(`tab.chat.approval.outcome.status.${status}`); }

function outcomeRowBody(r) {
  const fieldsHtml = r.fields.length
    ? `<dl class="chat-outcome-fields">${r.fields.map(f => `<dt>${escHtml(f.label)}</dt><dd>${escHtml(f.value)}</dd>`).join('')}</dl>` : '';
  const techHtml = r.tech ? `<details class="chat-outcome-tech"><summary>${escHtml(t('tab.chat.approval.outcome.tech'))}</summary><pre>${escHtml(r.tech)}</pre></details>` : '';
  return outcomeCheckHtml(r.check) + fieldsHtml + techHtml;
}

/**
 * SPEC §420/§428: green check / amber «not verifiable» / red «you approved X, the server acted on Y». ONE function for
 * every place an outcome is drawn (the history row, a grouped item, the approval card), so none can forget it.
 */
export function outcomeCheckHtml(check) {
  return check ? `<p class="chat-outcome-check chat-outcome-check--${escHtml(check.level)}" role="${check.level === 'bad' ? 'alert' : 'note'}">${icon(check.icon, { size: 14 })} ${escHtml(t(check.key, check.params))}</p>` : '';
}

function approvalOutcomeRowHtml(r, m) {
  const bodyHtml = outcomeRowBody(r);
  const headHtml = `<span class="chat-outcome-ico">${icon(appr.rowIcon(r.status), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.title)}</strong>${r.summary ? `<small>${escHtml(r.summary)}</small>` : ''}</span>
    <span class="chat-outcome-state">${escHtml(outcomeStatusLabel(r.status))}</span>`;
  return `<div class="chat-outcome chat-outcome--${escHtml(r.status)}" role="note" data-id="${escHtml(m.id)}">`
    + (bodyHtml ? `<details${r.check && r.check.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row" aria-label="${escHtml(t('tab.chat.approval.outcome.expand'))}">${headHtml}</summary>${bodyHtml}</details>`
      : `<div class="chat-outcome-row">${headHtml}</div>`) + '</div>';
}

function outcomeItemHtml(r) {
  const bodyHtml = outcomeRowBody(r);
  const headHtml = `<span class="chat-outcome-ico">${icon(appr.rowIcon(r.status), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.title)}</strong>${r.summary ? `<small>${escHtml(r.summary)}</small>` : ''}</span>
    <span class="chat-outcome-state">${escHtml(outcomeStatusLabel(r.status))}</span>`;
  return `<li class="chat-outcome chat-outcome--${escHtml(r.status)}">`
    + (bodyHtml ? `<details${r.check && r.check.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row">${headHtml}</summary>${bodyHtml}</details>`
      : `<div class="chat-outcome-row">${headHtml}</div>`) + '</li>';
}

function approvalOutcomeGroupHtml(list, m) {
  const rows = appr.sortOutcomeRows(list.map((e, i) => appr.outcomeRow(e, `${m.id}:${i}`)));
  const counts = appr.outcomeCounts(rows)
    .map(([k, n]) => t('tab.chat.approval.outcome.count', { n, status: outcomeStatusLabel(k).toLowerCase() })).join(', ');
  const worst = rows[0].status;
  const itemsHtml = rows.map(outcomeItemHtml).join('');
  // SPEC §428: a red or amber check inside the group shows on the group's own line, red opens it
  const gc = groupBadge(rows.map(r => r.check));
  return `<div class="chat-outcome chat-outcome--group chat-outcome--${escHtml(worst)}" role="note" data-id="${escHtml(m.id)}">
    <details${gc && gc.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row"><span class="chat-outcome-ico">${icon(appr.rowIcon(worst), { size: 16 })}</span>
      <span class="chat-outcome-main"><strong>${escHtml(t('tab.chat.approval.outcome.group_title', { n: rows.length }))}</strong><small>${escHtml(counts)}</small></span></summary>
      ${outcomeCheckHtml(gc)}<ul class="chat-outcome-rows">${itemsHtml}</ul></details></div>`;
}

function approvalOutcomeChipLine(ev, m) {
  const label = ev ? [ev.title, ev.summary].filter(Boolean).join(' · ') : t('tab.chat.approval.label');
  return `<div class="chat-sys-chip" role="note" data-id="${escHtml(m.id)}">`
    + `<span class="chat-sys-chip-ico" aria-hidden="true">${icon(appr.outcomeIcon(ev?.status), { size: 15 })}</span>`
    + `<span class="chat-sys-chip-text">${escHtml(label)}</span>`
    + (m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : '')
    + '</div>';
}

export function messageHtml(m, { isLastAssistant, busy, readOnly, category, footHtml = '' }) {
  if (m.role === 'user' && m.kind === 'background_result') return backgroundChipHtml(m);
  if (m.kind === 'approval_outcome') return approvalOutcomeChipHtml(m);
  const note = appr.noteView(m, S.current?.messages, S.approvals[S.current?.conv?.id]);   // SPEC §393
  if (note === 'hide') return '';
  if (note === 'trim') m = { ...m, content: appr.noteFirstLine(m.content) };
  const who = m.role === 'user'
    ? (m.sender || (S.me && S.me.display_name) || t('tab.chat.you'))
    : speakerName();
  const actions = [];
  const btn = (a, glyph, label) => `<button type="button" class="chat-icon" data-msg-act="${escHtml(a)}"
      data-msg="${escHtml(m.id)}" aria-label="${escHtml(label)}" title="${escHtml(label)}">${icon(glyph, { size: 17 })}</button>`;
  if (!m.local) {
    actions.push(btn('copy', 'content_copy', t('common.copy')));
    if (RP.canReply(m, { readOnly })) actions.push(btn('reply', 'format_quote', t('tab.chat.reply.reply')));
    if (m.role === 'user' && !busy && !readOnly) actions.push(btn('edit', 'edit', t('tab.chat.edit')));
    if (m.role === 'assistant' && isLastAssistant && !busy && !readOnly)
      actions.push(btn('regen', 'refresh', t('tab.chat.regenerate')));
    if ((category === 'assistant' || category === 'api') && !busy)
      actions.push(btn('promote', 'open_in_new', t('tab.chat.promote')));
    if (m.role === 'assistant' && !busy
        && firstNextcloud(chatFolders()) >= 0)
      actions.push(btn('save-file', 'upload', t('tab.chat.pf.save_action')));
    // SPEC §152: «Non va» → automatic diagnosis of this answer (the owner only)
    if (m.role === 'assistant' && !busy && canReport(S.current?.conv, S.me))
      actions.push(btn('feedback', 'thumb_down', t('tab.chat.feedback.action')));
  }
  let body;
  if (S.editing === m.id) {
    body = `<form class="chat-edit" data-edit="${escHtml(m.id)}">
      <textarea class="chat-edit-input" rows="3">${escHtml(displayContent(m))}</textarea>
      <div class="chat-form-actions">
        <button type="button" class="btn" data-act="edit-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('tab.chat.edit_send'))}</button>
      </div></form>`;
  } else if (m.role === 'assistant') {
    body = '<div class="chat-md">' + linkCitations(renderMarkdown(m.content, mdLabels()), m.sources) + '</div>';
  } else {
    body = `<div class="chat-plain">${escHtml(displayContent(m))}</div>`;
  }
  const tools = (m.tools || []).map(x => x && (x.tool || x.name)).filter(Boolean);
  const timeline = m.role === 'assistant' ? stepsHtml(m.steps, m.id, { fold: !codeView(), totalMs: m.timings?.total }) : '';
  const toolsHtml = tools.length && !timeline
    ? `<span class="chat-tools" title="${escHtml(tools.join(', '))}">⚙ ${escHtml(tools.slice(0, 3).join(', ') + (tools.length > 3 ? '…' : ''))}</span>` : '';
  const html = `
    <article class="chat-msg chat-msg--${escHtml(m.role)}" data-id="${escHtml(m.id)}">
      <div class="chat-msg-who">${m.role === 'assistant' ? `<span class="chat-msg-av" aria-hidden="true">${orb(24, { nohalo: true, core: 0.62 })}</span>` : ''}${escHtml(who)}${m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : ''}</div>`
    + (m.role === 'user' && m.mode === 'image'
      ? `<div class="chat-mode-badge">${icon('image', { size: 14 })}<span>${escHtml(t('tab.chat.image.badge'))}</span></div>` : '')
    + attachmentsHtml(m.attachments)
    + RP.quoteBlockHtml(m.reply_to, { escHtml, t, ...replyNames() })
    + timeline
    + (m.role === 'assistant' && !String(m.content || '').trim() && m.ask ? '' : '<div class="chat-bubble">' + body + '</div>')
    + (m.role === 'assistant' && art ? art.cardsHtml(messageRefs(m)) : '')
    + (m.role === 'assistant' ? sourcesHtml(m) : '')
    + (m.role === 'assistant' ? pf.citationsHtml(m, S.current?.conv) : '')
    + (m.role === 'assistant' && m.ask ? askCardHtml(m) : '')
    + (m.role === 'assistant' && m.mail_card ? mailCardSlotHtml(m) : '')
    + (m.role === 'assistant' && m.timers?.length ? timerCardsHtml(m, readOnly) : '')
    + footHtml
    + '<div class="chat-msg-foot">'
    + branchHtml(m) + toolsHtml + (m.role === 'assistant' ? costHtml(m, isLastAssistant) : '')
    + '<span class="chat-msg-actions">' + actions.join('') + '</span></div></article>';
  // OpenUI: a message with a card drawn inside it keeps its DOM (and the card's
  // running frame) across re-renders while its markup does not change
  return html.includes('data-art-inline=') || html.includes('data-mail-card=')
    ? html.replace('<article ', '<article data-keep="' + htmlSig(html) + '" ') : html;
}

/** «≈ 0,012 $» under a paid answer; the conversation total under the last one. */
function costHtml(m, isLast) {
  const p = paidCost(m.timings) || S.paidCosts[m.id] || null;
  if (!p) return '';
  const tot = isLast ? S.paidTotals[S.current?.conv?.id || ''] : null;
  const title = [p.model, p.input || p.output ? t('tab.chat.models.tokens', { input: p.input, output: p.output }) : '']
    .filter(Boolean).join(' · ');
  return `<span class="chat-cost" title="${escHtml(title)}">${escHtml('≈ ' + fmtMoney(p.amount, p.currency, lang))}`
    + (tot ? ` · ${escHtml(t('tab.chat.models.total', { amount: fmtMoney(tot.amount, tot.currency, lang) }))}` : '')
    + '</span>';
}

/** The model selector of the composer: «Automatico» + the registry's chat models. */
/**
 * SPEC §123: the one reasoning selector — «No ragionamento» / «Ragiona · Alto» …,
 * the options of whoever answers (server metadata); hidden for a model without reasoning.
 */
export function reasonPickHtml(ro) {
  const caps = reasonCaps();
  if (!caps || !caps.options.length) return '';
  const cur = reasonOption();
  const text = o => {
    const x = RS.optionText(o);
    const k = x.level ? RS.levelKey(x.level) : '';
    return t(x.key, x.level ? { level: k ? t(k) : x.level.charAt(0).toUpperCase() + x.level.slice(1) } : undefined);
  };
  const sel = pickOption(S.models || [], S.modelChoice);
  const hint = RS.costHintKey(cur, !!(sel && sel.paid));
  const title = t('tab.chat.reason_hint') + (hint ? ` ${t(hint)}` : '');
  // the same listbox menu as the model picker (js/chat/model-menu.js), no native <select>
  return menuHtml({
    attr: 'reason', current: cur, disabled: !!ro, label: t('tab.chat.reason_select.label'), title, t, escHtml,
    btnClass: cur !== RS.OFF ? 'chat-reason-pick--on' : '',
    options: caps.options.map(o => ({ key: o, label: text(o), location: null, available: true })),
  });
}

/**
 * SPEC §193.2: «Secondo parere» — ask ANOTHER model, an API model of the person's, about this conversation,
 * without changing the conversation's own model. One call; the answer joins the chat labelled with the model.
 * Offered only with an open conversation and an API model to pick.
 */
export function secondOpinionHtml(ro) {
  const apis = (S.models || []).filter(o => !o.auto && o.paid && o.available);
  const c = S.current && S.current.conv;
  if (!apis.length || !c || c.read_only || !S.current.messages?.length) return '';
  const busy = (S.turn && !S.turn.done) || S.secondBusy;
  return menuHtml({
    attr: 'second', current: '', placeholder: t('tab.chat.second.label'), disabled: !!ro || !!busy,
    label: t('tab.chat.second.label'), title: t('tab.chat.second.hint'), t, escHtml,
    options: apis.map(o => ({ key: o.key, label: o.label, location: o.location, available: true })),
  });
}

export async function askSecondOpinion(model) {
  const o = pickOption(S.models || [], model);
  const id = S.current?.conv?.id;
  if (!o || !o.paid || !id || S.secondBusy) return;
  const c = costPerMtok(o.cost, lang);
  const msg = [t('tab.chat.second.confirm', { model: o.label }), o.costNote || t('tab.chat.models.confirm_note'),
    c ? t('tab.chat.models.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
  if (!window.confirm(msg)) return;
  S.secondBusy = true; S.secondFor = id; S.secondLabel = t('tab.chat.second.asking', { model: o.label });
  renderMain(true); renderComposer();
  toast(S.secondLabel);
  try {
    await assist(`/v1/history/conversations/${encodeURIComponent(id)}/second-opinion`, { body: { model } });
    if (S.current?.conv?.id === id) await openConversation(id, { quiet: true });   // reloads the spend too
  } catch (e) {
    toast(errorText(e));
  } finally {
    S.secondBusy = false; S.secondLabel = '';
    if (alive()) { renderMain(true); renderComposer(); }
  }
}

export function modelPickHtml(ro) {
  const opts = S.models || [];
  // Built out even with a single («Automatico») entry on purpose: more are
  // coming (paid API models, later a local on-device one on a Mac app), and
  // the picker should already exist rather than appear the day a second
  // option does. Hidden only before the registry has loaded at all (null).
  if (!opts.length) return '';
  // one compact line per model: name + its location tag (SERVER/LOCAL/API); price and
  // the reason a model is unavailable live in the paid confirm dialog / disabled state
  // SPEC §197: the model's own name and a coloured tag of where it runs (API / locale), not a yellow «paid» select
  const cur = pickOption(opts, S.modelChoice);
  return menuHtml({
    attr: 'chat', current: cur ? cur.key : '', disabled: !!ro,
    label: t('tab.chat.models.label'), t, escHtml,
    options: opts.map(o => ({ key: o.key, available: o.available,
      label: o.auto ? (o.label || t('tab.chat.models.auto')) : o.label,
      location: o.auto ? 'server' : o.location, price: priceLine(o, lang, t) })),
  });
}

// ── step timeline (SPEC §23) ───────────────────────────────────────────────
function toolLabel(name) {
  return t(`tab.chat.steps.tool.${name}`, undefined, prettyTool(name));
}

function stepCallHtml(c) {
  const bits = [];
  if (c.args) bits.push(`<code>${escHtml(c.args)}</code>`);
  const st = c.status === 'running' ? t('tab.chat.steps.running')
    : c.status === 'error' ? t('tab.chat.steps.failed') : t('tab.chat.steps.ok');
  bits.push(escHtml(st));
  if (typeof c.results === 'number') bits.push(escHtml(t('tab.chat.steps.results', { count: c.results })));
  const d = fmtMs(c.ms);
  if (d) bits.push(escHtml(d));
  if (c.error) bits.push(escHtml(c.error));
  // SPEC §117: a consulted agent's own tool calls, nested under the consult
  const sub = Array.isArray(c.sub) && c.sub.length
    ? `<ul class="chat-step-calls chat-step-calls--sub">${c.sub.map(x => stepCallHtml({ ...x,
      args: [toolLabel(x.name), x.args].filter(Boolean).join(' ') })).join('')}</ul>` : '';
  return `<li class="chat-step-call${c.status === 'error' ? ' chat-step-call--error' : ''}">${bits.join(' · ')}${sub}</li>`;
}

/**
 * Condensed timeline above an answer: collapsed rows, one tap opens them.
 * `scope` keeps the open rows of THIS message open across re-renders.
 */
export function stepsHtml(steps, scope, { fold = false, totalMs = null, live = false } = {}) {
  // SPEC §37.3: the person may hide the reasoning entirely
  const shown = S.showThinking ? steps
    : (Array.isArray(steps) ? steps : []).filter(s => s?.kind !== 'reasoning');
  const rows = groupSteps(shown);
  if (!rows.length) return '';
  const row = (key, cls, label, body) => {
    const k = `${scope}:${key}`;
    const open = S.openSteps.has(k) ? ' open' : '';
    return `<details class="chat-step ${cls}" data-step-key="${escHtml(k)}"${open}>
      <summary aria-label="${escHtml(label)}"><span class="chat-step-label">${escHtml(label)}</span><span class="chat-step-chev" aria-hidden="true">›</span></summary>
      <div class="chat-step-body">${body}</div></details>`;
  };
  const one = r => {
    if (r.type === 'text') return '<div class="chat-step-text chat-md">' + renderMarkdown(r.text, mdLabels()) + '</div>';
    if (r.type === 'loop') {
      return `<div class="chat-step chat-step--loop" role="status"><span aria-hidden="true">${icon('warning', { size: 15 })}</span> ${escHtml(
        t('tab.chat.steps.loop', { tool: toolLabel(r.tool), n: r.count }))}</div>`;
    }
    if (r.type === 'task') {
      // one task of an ERI Code plan (§25.16): ✓ / ✗ / running, "1.2 · text"
      const mark = r.status === 'running' ? '' : r.status === 'error' ? '✗' : '✓';
      const label = [[r.task, r.text].filter(Boolean).join(' · '), fmtMs(r.ms), r.error].filter(Boolean).join(' — ');
      const cls = 'chat-step chat-step--task chat-step--task-' + r.status + (r.status === 'running' ? ' chat-step--running' : '');
      return `<div class="${escHtml(cls)}"${r.status === 'running' ? ' role="status"' : ''}>`
        + (mark ? `<span class="chat-step-mark" aria-hidden="true">${escHtml(mark)}</span> ` : '')
        + `<span class="chat-step-label">${escHtml(label)}</span></div>`;
    }
    if (r.type === 'compaction') {
      // the engine condensed its context (ERI Code; ERI Chat's condensation too): a divider
      const l = compactionLine(r);
      const cls = 'chat-step chat-step--compaction' + (r.status === 'running' ? ' chat-step--running' : '')
        + (r.status === 'error' ? ' chat-step--error' : '');
      return `<div class="${escHtml(cls)}" role="separator" aria-label="${escHtml(t(l.key, l.params))}">`
        + `<span class="chat-step-label">${escHtml(t(l.key, l.params))}</span></div>`;
    }
    if (r.type === 'perm') {
      const modeMap = { ask: 'classic', auto: 'semi_auto', plan: 'plan', bypass: 'full_auto' };
      const codeMode = modeMap[r.mode] || r.mode;
      const mode = ['ask', 'auto', 'plan', 'bypass'].includes(r.mode) ? t(`tab.chat.code.mode.${codeMode}`) : r.mode;
      return `<div class="chat-step chat-step--perm" role="note">${escHtml(t('tab.chat.steps.mode', { mode }))}</div>`;
    }
    if (r.type === 'net') {
      // SPEC §138: «Internet consentito per questa sessione» / revoked
      return `<div class="chat-step chat-step--perm" role="note">${escHtml(t(r.state === 'on' ? 'tab.chat.steps.net_on' : 'tab.chat.steps.net_off'))}</div>`;
    }
    if (r.type === 'model') {
      // SPEC §125: «Modello: Qwen 3.8 27B · Ragiona · Alto», same family as the mode note
      const model = [r.text, r.mode ? reasoningText(r.mode, t) : ''].filter(Boolean).join(' · ');
      return `<div class="chat-step chat-step--perm chat-step--model" role="note">${escHtml(t('tab.chat.code.model_note', { model }))}</div>`;
    }
    if (r.type === 'codetask') {
      // SPEC §144: an ERI Code session started from the chat — state, task, «Apri sessione», the PR
      const head = t(`tab.chat.code_task.${r.state}`, { project: r.project });
      const mode = r.mode ? t(`tab.chat.code_task.mode.${r.mode}`) : '';
      return `<div class="chat-step chat-step--shared chat-step--codetask chat-step--codetask-${escHtml(r.state)}" role="group" aria-label="${escHtml(head)}">`
        + `<span class="chat-step-mark" aria-hidden="true">${icon('code', { size: 17 })}</span>`
        + `<span class="chat-step-shared-text"><span class="chat-step-label">${escHtml(head)}</span>`
        + (r.task || mode ? `<small>${escHtml([r.task, mode].filter(Boolean).join(' · '))}</small>` : '') + '</span>'
        + (r.url ? `<a class="btn btn-sm chat-step-shared-dl" href="${escHtml(r.url)}" target="_blank" rel="noopener noreferrer">`
          + `${escHtml(t('tab.chat.code_task.open_pr'))}</a>` : '')
        + (r.session ? `<button type="button" class="btn btn-sm chat-step-shared-dl" data-code-open="${escHtml(r.session)}"`
          + ` data-code-space="${escHtml(r.space)}">${escHtml(t('tab.chat.code_task.open'))}</button>` : '')
        + '</div>';
    }
    if (r.type === 'shared') {
      // SPEC §137: a file ERI Code's agent handed over — «File condiviso: name · size» + Scarica
      const what = [r.name, fmtBytes(r.size)].filter(Boolean).join(' · ');
      const url = sharedFileUrl(BASE, r, viewSpaceId());
      return `<div class="chat-step chat-step--shared" role="group" aria-label="${escHtml(t('tab.chat.code.shared.label', { what }))}">`
        + `<span class="chat-step-mark" aria-hidden="true">${icon('attach_file', { size: 17 })}</span>`
        + `<span class="chat-step-shared-text"><span class="chat-step-label">${escHtml(t('tab.chat.code.shared.label', { what }))}</span>`
        + (r.note ? `<small>${escHtml(r.note)}</small>` : '') + '</span>'
        + (url ? `<a class="btn btn-sm chat-step-shared-dl" href="${escHtml(url)}" download="${escHtml(r.name)}" rel="noopener">`
          + `${icon('download', { size: 16 })}${escHtml(t('tab.chat.code.shared.download'))}</a>` : '')
        + '</div>';
    }
    if (r.type === 'auto' && r.readonly) {
      return `<div class="chat-step chat-step--auto"><span class="chat-step-mark" aria-hidden="true">✓</span> ${escHtml(
        t('tab.chat.steps.auto_readonly', { what: r.args }))}</div>`;
    }
    if (r.type === 'auto') {
      const what = [r.reason, r.args].filter(Boolean).join(' · ');
      return `<div class="chat-step chat-step--auto"><span class="chat-step-mark" aria-hidden="true">${icon('bolt', { size: 15 })}</span> ${escHtml(
        t('tab.chat.steps.auto_approved', { what }))}</div>`;
    }
    if (r.type === 'reasoning') return thinkHtml(r, scope);
    const name = toolLabel(r.name);
    // SPEC §117: «Chiedo a Finance…» / «Ha chiesto a Finance»
    const agentsAsked = r.name === 'consult_agent'
      ? [...new Set(r.calls.map(c => String(c.agent || '')).filter(Boolean))].join(', ') : '';
    const label = agentsAsked ? t(r.running ? 'tab.chat.steps.consulting' : 'tab.chat.steps.consulted', { agent: agentsAsked })
      : r.count > 1 ? t('tab.chat.steps.used_n', { tool: name, n: r.count })
        : t('tab.chat.steps.used', { tool: name });
    const cls = 'chat-step--tool' + (r.error ? ' chat-step--error' : '') + (r.running ? ' chat-step--running' : '');
    return row(r.key, cls, label, `<ul class="chat-step-calls">${r.calls.map(stepCallHtml).join('')}</ul>`);
  };
  const box = inner => `<div class="chat-steps" role="group" aria-label="${escHtml(t('tab.chat.steps.label'))}">${inner}</div>`;
  if (!fold) return box(rows.map(one).join(''));
  return box(timelineHtml(shown, scope, { totalMs, live, one }));
}

/**
 * SPEC §312.5 — the turn, in the order a person reads it: ONE «Thinking» expander (collapsed), ONE
 * compact «N steps» row (live: the current step and the time), the tools' progress lists, then the
 * interim text as normal message text, in order. The final answer is the bubble the caller draws below.
 */
function timelineHtml(steps, scope, { totalMs, live, one }) {
  const m = timelineModel(steps, { totalMs });
  const out = [];
  if (m.thinking) out.push(thinkingToggleHtml(m.thinking, scope));
  if (m.work && m.work.count) {
    const n = Math.max(1, m.work.count);
    let head = t(live ? 'tab.chat.now.steps_so_far' : 'tab.chat.now.steps', { count: n, n });
    if (live && m.work.current?.tool) head += ' · ' + toolLabel(m.work.current.tool);
    if (!live) head = [head, fmtTurn(m.work.ms)].filter(Boolean).join(' · ');
    const k = `${scope}:fold`;
    out.push(`<details class="chat-steps-fold${m.work.running ? ' chat-steps-fold--running' : ''}" data-step-key="${escHtml(k)}"${S.openSteps.has(k) ? ' open' : ''}>`
      + `<summary aria-label="${escHtml(head)}"><span class="chat-step-label">${escHtml(head)}</span>`
      + '<span class="chat-step-chev" aria-hidden="true">›</span></summary>'
      + `<div class="chat-steps-fold-body">${m.work.rows.map(one).join('')}</div></details>`);
  }
  for (const p of m.progress) out.push(progressCardHtml(p, scope));
  for (const x of m.texts) {
    out.push('<div class="chat-interim chat-md">' + linkCitations(renderMarkdown(x.text, mdLabels()), null, true) + '</div>');
  }
  for (const c of m.cards) out.push(one(c));
  return out.join('');
}

/** All the reasoning of the turn behind ONE toggle, collapsed by default (never logged). */
function thinkingToggleHtml(th, scope) {
  const k = `${scope}:thinking`;
  const label = th.running ? t('tab.chat.think.running') : t('tab.chat.think.done', { n: thoughtSeconds(th.ms) });
  const body = th.rows.filter(r => r.text).map(r => `<div class="chat-think-text">${escHtml(r.text)}</div>`).join('');
  const head = '<span class="chat-think-icon" aria-hidden="true">' + icon('lightbulb', { size: 15 }) + '</span><span class="chat-step-label">'
    + escHtml(label) + '</span>';
  if (!body) return `<div class="chat-step chat-think${th.running ? ' chat-think--running' : ''}"${th.running ? ' role="status"' : ''}>${head}</div>`;
  return `<details class="chat-step chat-think${th.running ? ' chat-think--running' : ''}" data-step-key="${escHtml(k)}"${S.openSteps.has(k) ? ' open' : ''}>`
    + `<summary aria-label="${escHtml(label)}">${head}<span class="chat-step-chev" aria-hidden="true">›</span></summary>`
    + `<div class="chat-step-body">${body}</div></details>`;
}

/** A tool's live progress list (SPEC §312.5b), with the person's animation preference. */
function progressCardHtml(p, scope) {
  const list = pl.cleanList(p.display);
  if (!list) return '';
  const key = `${scope}:${p.key}`;
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const html = progressListHtml(list, {
    key, expanded: S.plOpen.has(key), prev: S.plPrev.get(key), mode: pl.motion(S.animations, reduced),
    techOpen: S.openSteps.has(`${key}:tech`), raw: JSON.stringify(p.display, null, 2),
  }, { t, escHtml });
  S.plPrev.set(key, pl.snapshot(list.items));
  return html;
}

/**
 * The «Ragionamento» block (SPEC §37.2): collapsed by default; while the model
 * thinks, the latest line shows under the label and the open block streams.
 */
function thinkHtml(r, scope) {
  const k = `${scope}:${r.key}`;
  const isOpen = S.openSteps.has(k);
  const label = r.running ? t('tab.chat.think.running') : t('tab.chat.think.done', { n: thoughtSeconds(r.ms) });
  const head = '<span class="chat-think-icon" aria-hidden="true">' + icon('lightbulb', { size: 15 }) + '</span><span class="chat-step-label">'
    + escHtml(label) + '</span>';
  if (!r.text) {
    return '<div class="chat-step chat-think' + (r.running ? ' chat-think--running' : '') + '"'
      + (r.running ? ' role="status"' : '') + '>' + head + '</div>';
  }
  const preview = r.running && !isOpen ? lastLine(r.text) : '';
  return '<details class="chat-step chat-think' + (r.running ? ' chat-think--running' : '') + '" data-step-key="'
    + escHtml(k) + '"' + (isOpen ? ' open' : '') + '><summary aria-label="' + escHtml(label) + '">' + head
    + '<span class="chat-step-chev" aria-hidden="true">›</span></summary>'
    + '<div class="chat-step-body"><div class="chat-think-text">' + escHtml(r.text) + '</div></div></details>'
    + (preview ? '<div class="chat-think-preview" aria-hidden="true">' + escHtml(preview) + '</div>' : '');
}

/** «Fonti» under an answer (SPEC §37.1): number, domain badge, domain, title. */
function sourcesHtml(m) {
  const list = sourceList(m.sources);
  if (!list.length) return '';
  const label = t('tab.chat.sources.label');
  return '<div class="chat-sources" aria-label="' + escHtml(label) + '"><span class="chat-muted chat-muted--s">'
    + escHtml(label) + '</span>'
    + list.map(s => '<button type="button" class="chat-src" data-src="' + escHtml(String(s.n)) + '" title="'
      + escHtml(s.title + (s.url ? ' — ' + s.url : '')) + '">'
      + '<span class="chat-src-n">' + escHtml(String(s.n)) + '</span>'
      + '<span class="chat-src-badge chat-src-badge--' + escHtml(s.kind) + '" aria-hidden="true">' + escHtml(s.badge) + '</span>'
      + '<span class="chat-src-domain">' + escHtml(s.domain) + '</span>'
      + '<span class="chat-src-title">' + escHtml(s.title) + '</span>'
      // SPEC §156: «p. 12» when the cited passage has a PDF page
      + (s.page ? '<span class="chat-src-page">' + escHtml(t('tab.chat.sources.page_short', { n: s.page })) + '</span>' : '')
      + '</button>').join('')
    + '</div>';
}

/** A tapped [n] or «Fonti» chip: the page in a new tab, a Brain document in a dialog. */
export async function openSource(messageId, n) {
  const m = (S.current?.messages || []).find(x => x.id === messageId);
  const s = sourceList(m?.sources).find(x => x.n === n);
  if (!s) return;
  if (s.kind === 'web') { window.open(s.url, '_blank', 'noopener,noreferrer'); return; }
  const bk = modal('<h2 id="chat-src-h">' + escHtml(s.title) + '</h2>'
    + '<div class="chat-src-doc" aria-busy="true">…</div>'
    + '<div class="chat-form-actions">'
    + (s.link ? '<a class="btn" href="' + escHtml(s.link) + '" target="_blank" rel="noopener noreferrer">'
      + escHtml(t('tab.chat.sources.open_original')) + '</a>' : '')
    + '<span class="chat-grow"></span><button type="button" class="btn" data-close>'
    + escHtml(t('common.close')) + '</button></div>');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-src-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const box = bk.querySelector('.chat-src-doc');
  try {
    const q = new URLSearchParams({ doc_id: s.docId });
    if (s.userId) q.set('user_id', s.userId);
    const d = await assist('/v1/app/document?' + q.toString());
    const chunks = Array.isArray(d?.chunks) ? d.chunks : [];
    if (!chunks.some(c => String(c?.text || '').trim())) box.textContent = t('tab.chat.sources.empty');
    else {
      // SPEC §153.3: open at the passage the answer used (its chunk, the quote marked)
      const doc = sourceDocHtml(chunks, s);
      box.innerHTML = doc.html;
      if (doc.hit >= 0 || doc.page) {
        const where = document.createElement('p');
        where.className = 'chat-muted chat-muted--s chat-src-where';
        where.textContent = [doc.hit >= 0 ? t(s.quote ? 'tab.chat.sources.at_quote' : 'tab.chat.sources.at_passage') : '',
          doc.page ? t('tab.chat.sources.page', { n: doc.page }) : ''].filter(Boolean).join(' · ');
        box.before(where);
      }
      // SPEC §156: the original PDF in the browser's viewer, at the page
      const pdf = pdfPageUrl(BASE, d?.file_url, doc.page, s.quote);
      if (pdf) {
        const a = document.createElement('a');
        a.className = 'btn';
        a.href = pdf; a.target = '_blank'; a.rel = 'noopener noreferrer';
        a.textContent = doc.page ? t('tab.chat.sources.open_pdf_page', { n: doc.page }) : t('tab.chat.sources.open_pdf');
        bk.querySelector('.chat-form-actions')?.prepend(a);
      }
      const hit = box.querySelector('mark') || box.querySelector('.chat-src-chunk--hit');
      if (hit) requestAnimationFrame(() => hit.scrollIntoView({ block: 'center' }));
    }
  } catch (e) {
    box.textContent = errorText(e);
  }
  box.removeAttribute('aria-busy');
}

export function streamHtml() {
  const tr = S.turn;
  if (!tr && S.secondBusy && S.secondFor === S.current?.conv?.id) return secondWorkingHtml();
  if (!tr) return '';
  const content = tr.text
    ? '<div class="chat-md">' + linkCitations(renderMarkdown(tr.text, mdLabels()), null, true) + '</div>'
    : `<div class="chat-typing"><span></span><span></span><span></span></div>`;
  return `
    <article class="chat-msg chat-msg--assistant chat-msg--live" data-live="1">
      <div class="chat-msg-who"><span class="chat-msg-av" aria-hidden="true">${orb(24, { nohalo: true, core: 0.62, mode: 'speaking' })}</span>${escHtml(speakerName())}</div>`
    + stepsHtml(tr.steps, 'live', { fold: true, live: true }) + nowLineHtml(tr) + `
      <div class="chat-bubble">` + content + `</div>`
    // OpenUI: a card being written is a skeleton; once stored it is drawn here
    + (art ? art.cardsHtml(tr.artifacts, { pending: cardPending(tr.steps, tr.artifacts) }) : '') + `
      <div class="chat-status" aria-live="polite">${escHtml(tr.status || '')}</div>
    </article>`;
}

/** A second opinion is one long request: show a working bubble («Chiedo a X…») until the answer joins the chat. */
function secondWorkingHtml() {
  return `
    <article class="chat-msg chat-msg--assistant chat-msg--live" data-live-second="1">
      <div class="chat-msg-who"><span class="chat-msg-av" aria-hidden="true">${orb(24, { nohalo: true, core: 0.62, mode: 'speaking' })}</span>${escHtml(S.secondLabel || speakerName())}</div>
      <div class="chat-now" role="status" aria-live="polite"><span class="chat-now-dot" aria-hidden="true"></span>`
    + `<span class="chat-now-label">${escHtml(S.secondLabel || '')}</span></div>
      <div class="chat-bubble"><div class="chat-typing"><span></span><span></span><span></span></div></div>
    </article>`;
}

/**
 * SPEC §153.2: what ERI is doing right now, under the folded steps — the
 * step in words («Cerco nei documenti… · offerta luce»), the time since the
 * turn started (ticking: proof it is alive) and how many steps so far.
 */
function nowLineHtml(tr) {
  if (!tr || tr.done) return '';
  const v = nowLine(tr.steps, { status: tr.status, statusFresh: tr.statusFresh, writing: !!tr.text });
  if (v.kind === 'write') return '';           // the text itself streams below
  let label, detail = '';
  if (v.kind === 'status') label = v.text;
  else if (v.kind === 'tool') {
    label = v.tool === 'consult_agent' ? t('tab.chat.now.tool.consult_agent')
      : t(`tab.chat.now.tool.${v.tool}`, undefined, t('tab.chat.now.tool_generic', { tool: toolLabel(v.tool) }));
    detail = v.detail || '';
  } else if (v.kind === 'think') { label = t('tab.chat.now.think'); detail = v.detail || ''; }
  else label = t('tab.chat.now.wait');
  return '<div class="chat-now" role="status" aria-live="polite">'
    + '<span class="chat-now-dot" aria-hidden="true"></span>'
    + `<span class="chat-now-label">${escHtml(label)}</span>`
    + (detail ? `<span class="chat-now-detail">${escHtml(detail)}</span>` : '')
    + `<span class="chat-now-time" data-now-since="${escHtml(String(tr.startedAt))}">${escHtml(fmtElapsed(tr.elapsed()))}</span>`
    + '</div>';
}

/** `0:07`, `2:10`, `1:02:05`: the elapsed time of a running turn. */
function fmtElapsed(ms) {
  const s = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const h = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return (h ? `${h}:${String(mm).padStart(2, '0')}` : String(mm)) + ':' + String(ss).padStart(2, '0');
}

let nowTicker = null;
/** Ticks the elapsed time of the live line once a second (text only, no re-render). */
export function syncNowTicker() {
  const running = !!(S.turn && !S.turn.done);
  if (running && !nowTicker) {
    nowTicker = setInterval(() => {
      if (!alive() || !S.turn || S.turn.done) { clearInterval(nowTicker); nowTicker = null; return; }
      for (const el of root.querySelectorAll('.chat-now-time[data-now-since]'))
        el.textContent = fmtElapsed(Date.now() - Number(el.dataset.nowSince));
    }, 1000);
  } else if (!running && nowTicker) { clearInterval(nowTicker); nowTicker = null; }
}

export function emptyConversationHtml() {
  const p = S.projectId ? projectById(S.projectId) : null;
  const ag = currentAgent();
  const sub = ag ? (ag.description || t('tab.chat.agents.hello_sub'))
    : (p ? t('tab.chat.hello_project', { name: p.name }) : t('tab.chat.hello_sub'));
  const mark = ag ? agentAvatar(ag, 'chat-agent-av--l')
    // ERI's mark: the living orb (js/orb.js), as the dock and the apps
    : '<div class="chat-hello-mark" aria-hidden="true">' + orb(220, { interactive: true, rings: true, core: 0.4, live: true }) + '</div>';
  return `
    <div class="chat-hello">` + mark + `
      <h2>${escHtml(t('tab.chat.hello', { name: speakerName() }))}</h2>
      <p>${escHtml(sub)}</p>` + startersHtml(ag)
    + (p && !S.current ? pf.filesSectionHtml(p) : '') + `
    </div>`;
}
