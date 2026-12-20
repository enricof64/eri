// SPDX-License-Identifier: MPL-2.0
/**
 * Main area of the Chat page: ERI Code in this view (SPEC §91), the conversation pane, the composer, the context ring (SPEC §34), dictation and attachments.
 */
import { t, lang } from '../../i18n.js';
import { escHtml, toast, icon, orb } from '../../ui.js';
import * as SC from '../space-chat.js';
import { checkFiles, fileLimits } from '../stream.js';
import { patchLive, renderKeeping } from '../inline-cards.js';
import { mountMailCards } from '../mail-card-ui.js';
import { mountSecretCards } from '../secret-card-ui.js';
import { shareCardHtml } from '../share-card.js';
import { hideBrokenThumbs } from '../share-card-ui.js';
import * as pf from '../project-folders-ui.js';
import * as codeUi from '../code-ui.js';
import { sessionOfConversation } from '../code.js';
import * as browserUi from '../browser-ui.js';
import * as attUi from '../attachment-viewer.js';
import { localAtt } from '../attachment-model.js';
import { loads } from './files.js';
import * as cctx from '../chat-context.js';
import { usageTotal, fmtMoney } from '../models.js';
import { staleChoice } from '../reasoning.js';
import { hasDraft, insertDictation } from '../composer.js';
import * as RP from '../reply.js';
import * as IM from '../image-mode.js';
import { DictationRecorder } from '../dictation.js';
import { ICONS as UI } from '../layout.js';
import { spaceLabels } from './boot.js';
import { syncTimers } from './cards.js';
import {
  alive, art, assist, chatError, dictationRec, projectById, reasonCaps, reasonOption, styleCaps, styleShown, styleStop, renderQueued, root, S, setDictationRec,
  setRenderQueued, speakerName, viewSpace,
} from './core.js';
import { newChat, reloadCurrent } from './data.js';
import {
  emptyConversationHtml, messageHtml, secondModels, streamHtml,
  syncNowTicker,
} from './messages.js';
import { menuHtml, tagHtml } from '../model-menu.js';
import * as CM from '../composer-menus.js';
import { pickOption, priceLine } from '../models.js';
import { renderHead, renderPage } from './render.js';
import { approvalsHtml, replyNames, send } from './turns.js';

// ── ERI Code in this view (SPEC §91) ────────────────────────────────────────
// ONE conversation view: a Code conversation opens here, from any entry point
// (Recenti, the Code page, a notification, a link), with Code's extras plugged
// in by js/chat/code-ui.js (headline, status line, permission chip, «Modifiche»).

/** What the Code session of the current conversation shows; null = a plain chat. */
export function codeView() {
  return S.view === 'chat' && sessionOfConversation(S.current?.conv) ? codeUi.embedView() : null;
}

/** Follows (or stops following) the Code session of the conversation on screen. */
export function syncCode() {
  if (!root) return;
  const sid = S.view === 'chat' && codeUi.access() !== 'forbidden' ? sessionOfConversation(S.current?.conv) : null;
  const head = root.querySelector('.chat-code-head');
  const live = root.querySelector('.chat-code-live');
  if (sid) {
    if (codeUi.attachedTo() !== sid) {
      root.querySelector('.chat-page').innerHTML = '';
      head.innerHTML = codeUi.embedHeadHtml(); live.innerHTML = codeUi.embedLiveHtml();
      head.hidden = false; live.hidden = false;
      codeUi.attach(root.querySelector('.chat-main'), sid, {
        onChange: () => { if (alive() && S.view === 'chat') renderMain(false); },
        onLeave: () => newChat(),
      });
    }
    return;
  }
  if (codeUi.attachedTo()) codeUi.detach();
  if (head) { head.innerHTML = ''; head.hidden = true; }
  if (live) { live.innerHTML = ''; live.hidden = true; }
}

/** «ERI Code» where a chat has its agent picker: it leads to the Code page. */
export function codeMarkHtml() {
  return `<div class="chat-model-wrap"><button type="button" class="chat-model" data-act="code-page" title="${escHtml(t('tab.chat.nav.code'))}">`
    + '<span class="chat-model-mark" aria-hidden="true">' + UI.code + `</span><span class="chat-code-mark">${escHtml(t('tab.chat.code.chat.name'))}</span></button></div>`;
}

function renderCodeMain(v, scrollToEnd) {
  renderHead();
  const log = root.querySelector('.chat-log');
  const c = S.current;
  const near = scrollToEnd || log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const top = log.scrollTop;
  if (!v.gone && v.tab && v.tab !== 'activity') {
    log.innerHTML = codeUi.embedPanelHtml(v.tab);
  } else {
    // the session's turns once loaded; until then (or if it is gone) the conversation's archive
    const msgs = v.messages || c?.messages || [];
    const lastA = [...msgs].reverse().find(m => m.role === 'assistant');
    log.innerHTML = codeUi.embedLeadHtml() + msgs.map(m => messageHtml(m, {
      isLastAssistant: lastA && m.id === lastA.id, busy: !!v.active, readOnly: true, category: 'code',
      footHtml: v.messages ? codeUi.embedFootHtml(m) : '',
    })).join('') + codeUi.embedTailHtml();
  }
  renderComposer();
  codeUi.paint();
  log.scrollTop = near ? log.scrollHeight : top;
}

function renderCodeComposer(form, v) {
  const prev = form.querySelector('.chat-input');
  const draft = prev ? prev.value : '';
  if (!v.canSend) {
    form.innerHTML = `<div class="chat-code-closed" role="status">${icon('lock', { size: 16 })}<span>${escHtml(t(v.closedKey))}</span>`
      + (v.failed || v.gone ? `<button type="button" class="btn" data-act="code-reopen">${escHtml(t('tab.chat.code.chat.retry'))}</button>` : '') + '</div>';
    return;
  }
  form.innerHTML = `
    ${!ro && S.reply && S.reply.convId === S.current?.conv?.id
      ? RP.chipHtml(S.reply.quote, { escHtml, t, ...replyNames(), whatsapp: RP.isWhatsApp(S.current.conv) }) : ''}
    <div class="chat-compose-row">
      <textarea class="chat-input" rows="1" placeholder="${escHtml(v.hint)}" aria-label="${escHtml(v.hint)}">${escHtml(draft)}</textarea>
    </div>
    <div class="chat-compose-bar">
      <button type="button" class="code-permchip" data-code-act="perm-menu" aria-haspopup="menu" aria-expanded="false"></button>
      <span class="chat-grow"></span>
      ${v.active ? `<button type="button" class="chat-send chat-stop" data-act="stop" aria-label="${escHtml(t('tab.chat.stop'))}"
          title="${escHtml(t('tab.chat.stop'))}"${v.busy ? ' disabled' : ''}>${icon('stop', { size: 19, fill: true })}</button>` : ''}
      <button class="chat-send" aria-label="${escHtml(t('tab.chat.send'))}" title="${escHtml(t('tab.chat.send'))}"${v.busy ? ' disabled' : ''}>${icon('arrow_upward', { size: 19 })}</button>
    </div>`;
  autosize(form.querySelector('.chat-input'));
}

export function renderMain(scrollToEnd) {
  if (!alive()) return;
  if (S.view !== 'chat') { renderPage(); return; }
  const main = root.querySelector('.chat-main');
  if (main) main.dataset.view = 'chat';
  const cv = codeView();
  if (cv) { renderCodeMain(cv, scrollToEnd); return; }
  renderHead();
  const log = root.querySelector('.chat-log');
  const c = S.current;
  const busy = !!(S.turn && !S.turn.done);
  if (!c || (!c.messages.length && !S.turn)) {
    log.innerHTML = emptyConversationHtml();
    pf.mountFiles(log, projectById);
  } else {
    const lastA = [...c.messages].reverse().find(m => m.role === 'assistant');
    const readOnly = !!c.conv?.read_only;
    let html = c.hasMore
      ? `<button type="button" class="btn chat-earlier" data-act="earlier">${escHtml(t('tab.chat.load_earlier'))}</button>` : '';
    const divAfter = cctx.dividerAfter(c.messages, c.context);
    const divider = cctx.dividerHtml({ escHtml, t });
    html += c.messages.map(m => (m.local && S.turn?.condensed ? divider : '') + messageHtml(m, {
      isLastAssistant: lastA && m.id === lastA.id && c.messages[c.messages.length - 1] === m,
      busy, readOnly, category: c.conv?.category,
    }) + (m.id === divAfter ? divider : '')).join('');
    html += streamHtml();
    html += approvalsHtml();
    html += browserUi.chipHtml(S.browser[c.conv?.id], S.browserTs);
    if (!S.turn && c.confirm && c.confirm.kind === 'share' && shareCardHtml(c.confirm, { t, escHtml })) {
      html += shareCardHtml(c.confirm, { t, escHtml });   // SPEC §861: the file list before a public link is made
    } else if (!S.turn && c.confirm) {
      html += `<div class="chat-confirm" role="group">
        <p>${escHtml(c.confirm.text || '')}</p>
        <div class="chat-form-actions">
          <button type="button" class="btn" data-confirm="no">${escHtml(t('tab.chat.confirm_no'))}</button>
          <button type="button" class="btn btn--primary" data-confirm="yes">${escHtml(t('tab.chat.confirm_yes'))}</button>
        </div></div>`;
    }
    if (!S.turn && c.lastError) {
      const ei = chatError(c.lastError, c.lastError.what);
      const lastRole = c.messages[c.messages.length - 1]?.role;
      html += `<div class="chat-error" role="alert"><span>${escHtml(ei.text)}</span>`
        + (ei.code ? ` <code class="chat-error-code" title="${escHtml(t('tab.chat.err.code', { code: ei.code }))}">${escHtml(ei.code)}</code>` : '')
        + (ei.relogin ? ` <button type="button" class="btn" data-act="relogin">${escHtml(t('tab.chat.err.relogin'))}</button>`
          : ei.retry && lastRole === 'user' && !c.conv?.read_only ? ` <button type="button" class="btn" data-act="regenerate-last">${escHtml(t('tab.chat.retry'))}</button>` : '')
        + '</div>';
    }
    renderKeeping(log, html);
    art?.mountInline(log);
    hideBrokenThumbs(log);
    mountMailCards(log, { assist, t, toast, readOnly: () => !!S.current?.conv?.read_only });
    // SPEC §838: a finished secure card asks for ONE follow-up turn that carries only the card id
    mountSecretCards(log, { assist, t, report: id => {
      const go = n => (S.turn && !S.turn.done && n < 20 ? setTimeout(() => go(n + 1), 500) : send('', { secretCardId: id }));
      go(0);
    } });
  }
  syncTimers();
  syncNowTicker();
  renderComposer();
  if (scrollToEnd) log.scrollTop = log.scrollHeight;
  const ed = log.querySelector('.chat-edit-input');
  if (ed) { ed.focus(); ed.setSelectionRange(ed.value.length, ed.value.length); }
}

export function scheduleStreamRender() {
  if (renderQueued) return;
  setRenderQueued(true);
  requestAnimationFrame(() => { setRenderQueued(false); renderStream(); });
}

export function renderStream() {
  if (!alive()) return;
  const log = root.querySelector('.chat-log');
  const live = log.querySelector('[data-live]');
  const near = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  if (!live) { renderMain(true); return; }
  const tmp = document.createElement('div');
  tmp.innerHTML = streamHtml();
  // the text streams around a card already drawn in the answer (OpenUI)
  patchLive(live, tmp.firstElementChild);
  art?.mountInline(live.isConnected ? live : log);
  if (near) log.scrollTop = log.scrollHeight;
}

export function renderComposer() {
  const form = root.querySelector('.chat-composer');
  if (!form) return;
  const cv = codeView();
  if (cv) { renderCodeComposer(form, cv); return; }
  const busy = !!(S.turn && !S.turn.done);
  const ro = !!S.current?.conv?.read_only;
  const prev = form.querySelector('.chat-input');
  const draft = prev ? prev.value : '';
  // «Lavoro · Acme Care»: in a work space the composer names the world (§7.1)
  const ws = viewSpace();
  const showSpace = ws ? spaceLabels() : false;
  const where = ws ? SC.spaceLabel(ws.name || '', (projectById(S.current?.conv?.project_id || S.projectId) || {}).name || '', showSpace) : '';
  // SPEC §29.1: the Deep Search hint replaces the normal placeholder while it's on
  const imgOn = !!S.imageOffer && S.imageMode;
  const armed = !imgOn && !!S.secondArmed && secondModels().length > 0;
  const ph = imgOn ? t('tab.chat.image.placeholder') : armed ? t('tab.chat.second.placeholder') : S.deepResearch ? t('tab.chat.deep_research.placeholder')
    : where ? t('tab.chat.space.placeholder', { where, name: speakerName() })
    : t('tab.chat.placeholder', { name: speakerName() });
  const filesBlocked = !loads.allReady(S.files);          // SPEC §894.3: a file still being read (or unreadable) holds the send
  const ready = (hasDraft(draft, !!S.files.length) && !filesBlocked) || armed;
  const dictating = S.dictation === 'recording';
  form.innerHTML = `
    ${S.files.length ? attUi.attachmentsHtml(S.files.map(f => ({ ...localAtt(f), load: loads.state(f) })), { pending: true }) : ''}
    ${ro ? `<div class="chat-muted chat-muted--s">${escHtml(t('tab.chat.read_only'))}</div>` : ''}
    <div class="chat-compose-row">
      <textarea class="chat-input" rows="1" placeholder="${escHtml(ph)}"
        aria-label="${escHtml(ph)}"${ro ? ' disabled' : ''}>${escHtml(draft)}</textarea>
    </div>
    <div class="chat-compose-bar">
      ${plusHtml(ro, busy, armed)}
      <button type="button" class="chat-icon" data-act="dictate" aria-pressed="${dictating ? 'true' : 'false'}"
        aria-label="${escHtml(t('tab.chat.dictate'))}" title="${escHtml(t('tab.chat.dictate'))}"
        ${ro || S.dictation === 'transcribing' || (busy && S.dictation === 'idle') ? ' disabled' : ''}>${icon('mic', { size: 19, fill: S.dictation !== 'idle' })}</button>
      <input type="file" class="chat-file" multiple hidden>
      ${imgOn ? imageEntryHtml() + imageModelHtml(ro) : activePillsHtml(ro, busy, armed) + modelPillHtml(ro)}
      <span class="chat-grow"></span>` + ctxRingHtml(ro, busy) + `
      ${busy
        ? `<button type="button" class="chat-send chat-stop" data-act="stop" aria-label="${escHtml(t('tab.chat.stop'))}"
            title="${escHtml(t('tab.chat.stop'))}"${S.turnKind === 'regenerate' ? ' disabled' : ''}>${icon('stop', { size: 19, fill: true })}</button>`
        : `<button class="chat-send${ready ? ' chat-send--ready' : ''}${S.voiceOpen ? ' chat-send--voice' : ''}"
            aria-label="${escHtml(t(ready ? 'tab.chat.send' : 'tab.chat.voice.start'))}" title="${escHtml(t(ready ? 'tab.chat.send' : 'tab.chat.voice.start'))}"${ro || (filesBlocked && !armed) ? ' disabled' : ''}>
            <span class="chat-send-icon chat-send-icon--orb">${orb(34, { nohalo: true, live: true })}</span>
            <span class="chat-send-icon chat-send-icon--arrow">${icon('arrow_upward', { size: 19 })}</span>
          </button>`}
    </div>`;
  autosize(form.querySelector('.chat-input'));
}

// ── «Generate image» (SPEC §718) ────────────────────────────────────────────
/** SPEC §718/§722: the removable «Image» chip while the mode is on (the entry itself is in the «+» menu). */
function imageEntryHtml() {
  if (!S.imageOffer || !S.imageMode) return '';
  return `<button type="button" class="chat-chip chat-chip--image" data-act="image-mode" aria-pressed="true"
    aria-label="${escHtml(t('tab.chat.image.remove'))}" title="${escHtml(t('tab.chat.image.remove'))}">`
    + `${icon('image', { size: 16, fill: true })}<span>${escHtml(t('tab.chat.image.chip'))}</span>${icon('close', { size: 15 })}</button>`;
}

// ── the «+» menu, the active pills, the model picker (SPEC §722) ────────────
/** The «+» button and, open, its menu (or the second-opinion model list). What a mode hides is not offered. */
function plusHtml(ro, busy, armed) {
  const imgOn = !!S.imageOffer && S.imageMode;
  const second = !imgOn ? secondModels() : [];
  const items = {
    attach: imgOn ? null : { disabled: ro },
    folder: imgOn ? null : { disabled: ro },
    image: S.imageOffer ? { on: imgOn, disabled: !imgOn && !IM.canUse({ offer: S.imageOffer, files: S.files.length, readOnly: ro, busy, editing: !!S.editing }) } : null,
    deep: imgOn ? null : { on: S.deepResearch, disabled: ro || busy },
    second: second.length ? { on: armed, label: armed ? (pickOption(S.models || [], S.secondArmed)?.label || '') : '', disabled: ro || busy || S.secondBusy } : null,
  };
  const picker = S.pickScreen === 'second' ? secondPickerHtml() : '';
  return '<span class="chat-plus-wrap"><button type="button" class="chat-icon chat-plus" data-act="plus" aria-haspopup="menu"'
    + ` aria-expanded="${S.plusMenu ? 'true' : 'false'}" aria-label="${escHtml(t('tab.chat.plus.label'))}" title="${escHtml(t('tab.chat.plus.label'))}"${ro ? ' disabled' : ''}>`
    + `${icon('add', { size: 21 })}</button>`
    + (S.plusMenu ? '<div class="cmenu-scrim" data-act="pop-close"></div>' + CM.plusMenuHtml({ t, escHtml, icon, items }) : '')
    + picker + '</span>';
}

/** Deep Search / Second opinion while on: a filled, removable pill. Deep Search has no options: only the ✕ . */
function activePillsHtml(ro, busy, armed) {
  let h = '';
  if (S.deepResearch) {
    h += `<span class="chat-pill chat-pill--on" title="${escHtml(t('tab.chat.deep_research.hint'))}">${icon('travel_explore', { size: 16 })}`
      + `<span>${escHtml(t('tab.chat.deep_research.toggle'))}</span>`
      + `<button type="button" class="chat-pill-x" data-act="deep-research" aria-label="${escHtml(t('tab.chat.deep_research.remove'))}">${icon('close', { size: 15 })}</button></span>`;
  }
  if (armed) {
    const o = pickOption(S.models || [], S.secondArmed);
    h += `<span class="chat-pill chat-pill--on" title="${escHtml(t('tab.chat.second.hint'))}">${icon('lightbulb', { size: 16 })}`
      + `<button type="button" class="chat-pill-main" data-act="second-open" aria-label="${escHtml(t('tab.chat.second.change'))}">`
      + `${escHtml(t('tab.chat.second.pill', { model: o ? o.label : '' }))}</button>`
      + `<button type="button" class="chat-pill-x" data-act="second-off" aria-label="${escHtml(t('tab.chat.second.remove'))}">${icon('close', { size: 15 })}</button></span>`;
  }
  return h;
}

function pickerCtx(screen) {
  const opts = S.models || [];
  const caps = reasonCaps();
  const cur = pickOption(opts, S.modelChoice);
  return { screen, options: opts, current: cur ? cur.key : '', caps, effort: reasonOption(),
    style: styleShown() ? styleCaps() : null, styleStop: styleStop(), stale: staleChoice(caps, S.reason), moreOpen: S.moreModels, lang, t, escHtml, icon,
    price: o => priceLine(o, lang, t), secondCurrent: S.secondArmed, spaceScoped: S.modelsSpaceScoped, pins: S.chatPrefs.pinnedModels, canPin: true, surface: S.modelsSurface };
}

function secondPickerHtml() {
  return '<div class="mpick-scrim" data-act="pop-close"></div><div class="mpick-pop mpick-pop--plus">' + CM.modelPickerHtml(pickerCtx('second')) + '</div>';
}

/** The model pill (name, tag, always the thinking state) and its picker. */
function modelPillHtml(ro) {
  const opts = S.models || [];
  if (!opts.length) return '';
  const cur = pickOption(opts, S.modelChoice);
  const caps = reasonCaps();
  const mark = CM.pillMark({ caps, effort: reasonOption(), t });
  const dotCls = reasonOption() === 'off' ? 'chat-pill-dot is-off' : 'chat-pill-dot';
  const ariaMark = mark ? ', ' + escHtml(t('tab.chat.reason_select.pill', { state: mark })) : '';
  const name = cur.auto ? (cur.label || t('tab.chat.models.auto')) : cur.label;
  const open = S.pickScreen === 'model';
  return '<span class="chat-mpick-wrap"><button type="button" class="chat-pill chat-pill--model" data-act="pick-open" aria-haspopup="dialog"'
    + ` aria-expanded="${open ? 'true' : 'false'}" aria-label="${escHtml(t('tab.chat.models.label'))}: ${escHtml(name)}` + ariaMark + `"${ro ? ' disabled' : ''}>`
    + `<span class="chat-pill-name">${escHtml(name)}</span>${tagHtml(cur.auto ? 'server' : cur.location, { t, escHtml })}`
    + (mark ? `<span class="chat-pill-mark" title="${escHtml(t('tab.chat.pick.effort'))}"><span class="` + dotCls + `" aria-hidden="true"></span>${escHtml(mark)}</span>` : '')
    + `<span class="mmenu-caret" aria-hidden="true">\u25be</span></button>`
    + (open ? '<div class="mpick-scrim" data-act="pop-close"></div><div class="mpick-pop">' + CM.modelPickerHtml(pickerCtx(S.pickScreen)) + '</div>' : '')
    + '</span>';
}

/** The model selector of the image mode: exactly the server's models, «paid» on the billed ones. A single one is a label. */
function imageModelHtml(ro) {
  const offer = S.imageOffer;
  if (!offer) return '';
  const rows = IM.optionRows(offer, t('tab.chat.image.paid'));
  const cur = IM.chosenModel(offer, S.imageModel);
  if (rows.length === 1) return `<span class="chat-image-model">${escHtml(rows[0].label)}</span>`;
  return menuHtml({ attr: 'image', current: cur, disabled: !!ro, label: t('tab.chat.image.model'), t, escHtml,
    options: rows.map(r => ({ key: r.key, label: r.label, available: true })) });
}

// ── context ring (SPEC §34) ─────────────────────────────────────────────────
function ctxRingHtml(ro, busy) {
  const ctx = S.current?.context;
  if (!ctx || !S.current?.conv) return '';
  // SPEC §197: what this chat has cost on API models (the main model, a second opinion, an advisor)
  const tot = S.paidTotals[S.current.conv.id];
  const spend = tot && tot.amount > 0 ? t('tab.chat.models.total', { amount: '≈ ' + fmtMoney(tot.amount, tot.currency, lang) }) : '';
  return '<span class="chat-ctx-wrap">' + (spend ? '<span class="chat-ctx-cost">' + escHtml(spend) + '</span>' : '')
    + cctx.chatRingHtml(ctx, { escHtml, t, open: S.ctxMenu })
    + (S.ctxMenu ? cctx.chatPopoverHtml(ctx, { escHtml, t, lang, busy: S.ctxBusy, disabled: ro || busy, spend }) : '')
    + '</span>';
}

/** The conversation's total spend on API models (every kind of use: turns, second opinions), for the ring. */
export async function loadChatCost(cid) {
  if (!cid || !(S.models || []).some(o => o.paid)) return;
  try {
    const tot = usageTotal(await assist(`/v1/models/paid/usage?ref=${encodeURIComponent(cid)}&days=366`));
    if (tot) S.paidTotals[cid] = tot;
  } catch { /* the ring simply shows no spend */ }
  if (alive() && S.current?.conv?.id === cid) renderComposer();
}

/** «Condensa ora»: the older turns become the summary now. */
export async function condenseNow() {
  const cid = S.current?.conv?.id;
  if (!cid || S.ctxBusy || (S.turn && !S.turn.done)) return;
  S.ctxBusy = true;
  renderComposer();
  try {
    const r = await assist(`/v1/history/conversations/${encodeURIComponent(cid)}/condense`, { body: {} });
    if (S.current?.conv?.id === cid) {
      await reloadCurrent();
      if (r?.context) S.current.context = { ...r.context };
    }
    toast(t('tab.chat.context.done', { n: r?.dropped_turns ?? 0 }));
  } catch (e) {
    toast(t(cctx.condenseErrorKey(e?.code)));
  } finally {
    S.ctxBusy = false;
    S.ctxMenu = false;
    if (alive()) renderMain(false);
  }
}

/** The voice conversation of the web dashboard (js/voice-chat.js), opened from the composer's idle orb. */
export function openVoice() {
  if (S.voiceOpen) return;
  import('../../voice-chat.js').then(m => m.openVoiceChat()).catch(() => toast(t('voice.err.generic')));
}

export function autosize(ta) {
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 240) + 'px';
}

/** The send control's idle orb ↔ ready arrow (SPEC parity with Android's
 * ComposerVoice.primary): recomputed on every keystroke without a full
 * renderComposer(), which would drop the caret. */
export function updateSendLook(text) {
  const btn = root?.querySelector('.chat-send:not(.chat-stop)');
  if (!btn) return;
  const blocked = !loads.allReady(S.files);
  const ready = hasDraft(text, !!S.files.length) && !blocked;
  btn.classList.toggle('chat-send--ready', ready);
  if (!S.secondArmed) btn.disabled = blocked || !!S.current?.conv?.read_only;
  const label = t(ready ? 'tab.chat.send' : 'tab.chat.voice.start');
  btn.setAttribute('aria-label', label);
  btn.title = label;
}

/** Composer mic button: tap to record, tap again to stop and transcribe
 * (js/chat/dictation.js), then the text is merged into whatever is already
 * typed (js/chat/composer.js's insertDictation — never overwrites a draft). */
export function toggleDictation() {
  if (S.dictation === 'transcribing') return;
  if (!dictationRec) {
    setDictationRec(new DictationRecorder({
      onState: s => { S.dictation = s; if (alive()) renderComposer(); },
      onText: text => {
        const ta = root?.querySelector('.chat-input');
        if (!ta) return;
        ta.value = insertDictation(ta.value, text);
        autosize(ta);
        updateSendLook(ta.value);
        ta.focus();
      },
      onError: () => { if (alive()) toast(t('tab.chat.dictate_error')); },
    }));
  }
  if (S.dictation === 'idle') dictationRec.start(); else dictationRec.stop();
}

// A read finished (or failed): the chips and the send control follow (SPEC §894.3).
loads.configure({
  onChange: () => { if (alive() && S.view === 'chat') renderComposer(); },
  onFailed: f => toast(t('tab.chat.files.read_failed', { name: f.name })),
});

// ── events ───────────────────────────────────────────────────────────────────
export function addFiles(list) {
  const next = S.files.concat(Array.from(list || []));
  const why = checkFiles(next);
  if (why) { toast(t(`tab.chat.files.${why}`, { max: why === 'count' ? fileLimits().files : fileLimits().mb })); return; }
  S.files = next;
  loads.sync(S.files);                      // SPEC §894.3: each new file is read now, its chip spins until then
  S.imageMode = false;                      // a picture request has no attachments
  renderComposer();
}
