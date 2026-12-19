// SPDX-License-Identifier: MPL-2.0
/**
 * Event binding of the Chat page: one delegated bind() for clicks, inputs, keys and drops on the page root.
 */
import { openPanel as openConsultPanel } from '../consult-card.js';
import { toggleOpen as toggleBoardOpen, boardModel } from '../board-card.js';
import { boardFor, setHost as setBoardHost, startBoard, stopBoard, stopCard } from './board.js';
import { t } from '../../i18n.js';
import { toast } from '../../ui.js';
import * as SC from '../space-chat.js';
import * as AF from '../agent-filter.js';
import { openAgendaPanel, openSchedulesPanel } from '../automation-ui.js';
import { openTrashPanel } from '../trash-ui.js';
import { openFeedback } from '../feedback-ui.js';
import { editParent } from '../stream.js';
import * as pf from '../project-folders-ui.js';
import * as codeUi from '../code-ui.js';
import * as studioUi from '../studio-ui.js';
import * as appr from '../approvals.js';
import * as browserUi from '../browser-ui.js';
import * as attUi from '../attachment-viewer.js';
import { localAtt } from '../attachment-model.js';
import * as RS from '../reasoning.js';
import { pickOption } from '../models.js';
import * as RP from '../reply.js';
import { handleShareClick } from '../share-card-ui.js';
import * as IM from '../image-mode.js';
import { attachSwipe } from '../reply-ui.js';
import {
  chatFilesModal, closeSide, deleteConversation, dismissSide, exportConversation, linkChatFolder,
  moveConversation, openSide, patchConversation, projectForm, renameConversation, unlinkChatFolder,
} from './actions.js';
import { boot, moveProject, openBrainProject, refreshLists } from './boot.js';
import {
  galleryAction, openStudio, pickFromGallery, renderGalleryBody, sendAskAnswer, timerAction,
} from './cards.js';
import {
  alive, art, assist, copyText, currentAgent, errorText, findMessage, projectById, root, S, searchTimer,
  setSearchTimer, store, viewSpace,
} from './core.js';
import {
  loadConversations, loadCounts, loadEarlier, loadProjects, newChat, openConversation, openFromList,
  saveReason, setAgentFilter, setCategory, toggleThinking, togglePinnedModel,
} from './data.js';
import {
  addFiles, autosize, codeView, condenseNow, openVoice, renderComposer, renderMain, toggleDictation,
  updateSendLook,
} from './main.js';
import { sliderOption } from '../pick-sliders.js';
import { askSecondOpinion, openSource, secondModels } from './messages.js';
import { loads } from './files.js';
import {
  loadAllArtifacts, openArtifact, openProject, renderAgentFilter, renderCats, renderHead, renderList,
  renderPage, renderScope, renderSideChrome, showView,
} from './render.js';
import {
  decideApproval, decideBatch, gotoQuoted, promote, regenerate, send, startReply, stop, switchBranch,
  syncGroupButtons,
} from './turns.js';

// init() runs again on the same element (a view in another space): bind its listeners once.
const boundRoots = new WeakSet();
export function bind() {
  setBoardHost({ call: assist, currentId: () => S.current?.conv?.id || '', redraw: () => { if (alive()) renderMain(true); } });   // SPEC §915
  if (boundRoots.has(root)) return;
  boundRoots.add(root);
  attUi.bindOpen(root, el => {                       // SPEC §313: open a sent or pending attachment
    if (el.closest('.chat-atts--pending')) return S.files.map(f => localAtt(f));
    const id = el.closest('[data-id]')?.dataset.id;
    return (findMessage(id)?.attachments) || [];
  });
  attachSwipe(root, startReply, id => RP.canReply(findMessage(id), { readOnly: !!S.current?.conv?.read_only }));                     // SPEC §350: swipe a message to the right
  root.addEventListener('click', async e => {
    const x = e.target;
    // popovers close on any click outside them
    if (S.modelMenu && !x.closest('.chat-model-wrap')) { S.modelMenu = false; renderHead(); }
    if (S.ctxMenu && !x.closest('.chat-ctx-wrap')) { S.ctxMenu = false; renderComposer(); }
    if (S.footMenu && !x.closest('.chat-foot-me')) { S.footMenu = false; renderSideChrome(); }
    const boardTog = x.closest('[data-board-toggle]');
    if (boardTog) { const b = boardFor(boardTog.dataset.boardToggle); if (b) { toggleBoardOpen(boardModel(b.snap)); renderMain(true); } return; }
    const boardStop = x.closest('[data-board-stop]');
    if (boardStop) { stopBoard(boardStop.dataset.boardStop); return; }
    const boardStart = x.closest('[data-board-start]');
    if (boardStart) { startBoard(boardStart.dataset.boardStart); return; }
    const boardCard = x.closest('[data-board-stop-card]');
    if (boardCard) { stopCard(boardCard.dataset.board, boardCard.dataset.boardStopCard); return; }
    const consultOpen = x.closest('[data-consult-open]');
    if (consultOpen) { e.preventDefault(); openConsultPanel(consultOpen.dataset.consultOpen); return; }
    // the consult card's Stop: the same as the composer's (the turn stops, and the consult with it)
    if (x.closest('[data-consult-stop]')) { e.preventDefault(); stop(); return; }
    const agentPick = x.closest('[data-agent-pick]');
    if (agentPick) { setAgentFilter(AF.narrow(S.agentFilter, agentPick.dataset.agentPick)); return; }
    // the «⋯» menu closes on a click outside it, and after picking an item
    if (S.headMenu && (!x.closest('.chat-head-more') || x.closest('.chat-head-menu [data-act]'))) { S.headMenu = false; renderHead(); }
    if (art?.handleClick(x)) { renderHead(); return; }
    if (S.galMenu && !x.closest('.chat-gal-menu-wrap')) { S.galMenu = null; renderPage(); }
    const cite = x.closest('[data-cite],[data-src]');
    if (cite) {
      openSource(cite.closest('[data-id]')?.dataset.id, Number(cite.dataset.cite || cite.dataset.src));
      return;
    }
    const gp = x.closest('[data-gal-pick]');
    if (gp) { pickFromGallery(gp.dataset.galPick); return; }
    const gm = x.closest('[data-gal-menu]');
    if (gm) {
      S.galMenu = S.galMenu === gm.dataset.galMenu ? null : gm.dataset.galMenu;
      renderPage();
      root.querySelector('.chat-gal-menu [role="menuitem"]')?.focus();
      return;
    }
    const gd = x.closest('[data-gal-do]');
    if (gd) { galleryAction(gd.dataset.galDo, gd.dataset.id); return; }
    if (x.closest('[data-gal-new]')) { openStudio(null); return; }
    const plt = x.closest('[data-pl-toggle]');
    if (plt) { const k = plt.dataset.plToggle; if (S.plOpen.has(k)) S.plOpen.delete(k); else S.plOpen.add(k); renderMain(false); return; }
    const ap = x.closest('[data-approval]');
    if (ap) {
      // The decision needs an explicit, TRUSTED click (a real gesture): a
      // programmatic click from model-generated content must never approve
      // or deny anything by itself (SPEC §26.3). The card button only opens
      // the confirmation modal.
      if (e.isTrusted) {
        S.approvalConfirm = { id: ap.dataset.id, decision: ap.dataset.approval,
                              remember: ap.dataset.remember === '1' };
        renderMain(false);
      }
      return;
    }
    // SPEC §312: the group card. Same rule as the single card: only a TRUSTED click decides.
    const bi = x.closest('[data-batch-item]');
    if (bi) {
      // ticking a higher-risk item IS its individual confirmation: a real gesture only
      if (!e.isTrusted) { e.preventDefault?.(); return; }
      const gid = bi.closest('[data-group]')?.dataset.group;
      if (gid && S.approvalSel[gid]) S.approvalSel[gid] = appr.toggleSelection(S.approvalSel[gid], bi.dataset.batchItem);
      syncGroupButtons(gid);          // no re-render: the keyboard focus stays on the checkbox
      return;
    }
    const ba = x.closest('[data-batch-all]');
    if (ba) {
      const gid = ba.dataset.group;
      const grp = appr.layout(S.approvals[S.current?.conv?.id] || []).find(z => z.type === 'group' && z.id === gid);
      if (grp && S.approvalSel[gid]) {
        S.approvalSel[gid] = appr.setAll(S.approvalSel[gid], grp.cards, ba.dataset.batchAll === '1');
        root.querySelectorAll(`[data-group="${CSS.escape(gid)}"] [data-batch-item]`).forEach(cb => {
          cb.checked = S.approvalSel[gid].on.has(cb.dataset.batchItem);
        });
      }
      syncGroupButtons(gid);
      return;
    }
    const bap = x.closest('[data-batch-approve]');
    if (bap) { if (e.isTrusted) { S.approvalConfirm = { group: bap.dataset.batchApprove }; renderMain(false); } return; }
    const bcf = x.closest('[data-batch-confirm]');
    if (bcf) { if (e.isTrusted && S.approvalConfirm?.group === bcf.dataset.batchConfirm) decideBatch(bcf.dataset.batchConfirm, 'approve'); return; }
    const bda = x.closest('[data-batch-deny-all]');
    if (bda) { if (e.isTrusted) decideBatch(bda.dataset.batchDenyAll, 'deny'); return; }
    const bdo = x.closest('[data-batch-deny-one]');
    if (bdo) {
      if (e.isTrusted) decideBatch(bdo.closest('[data-group]')?.dataset.group, 'deny', bdo.dataset.batchDenyOne);
      return;
    }
    if (x.closest('[data-batch-dismiss]')) { delete S.batchLast[S.current?.conv?.id]; renderMain(false); return; }
    const ac = x.closest('[data-approval-confirm]');
    if (ac) {
      // Same rule for the confirmation itself: trusted click only, and it
      // must be the confirmation of the card it belongs to.
      if (e.isTrusted && S.approvalConfirm && S.approvalConfirm.id === ac.dataset.id) {
        const { id, decision, remember } = S.approvalConfirm;
        decideApproval(id, decision, remember === true || ac.dataset.remember === '1');
      }
      return;
    }
    if (x.closest('[data-approval-cancel]')) { S.approvalConfirm = null; renderMain(false); return; }
    const bl = x.closest('[data-browser-live]');
    if (bl) { const b = S.browser[S.current?.conv?.id]; if (b && b.id === bl.dataset.browserLive) browserUi.openLive(b); return; }
    const co = x.closest('[data-code-open]');
    if (co && /^[A-Za-z0-9_-]{1,64}$/.test(co.dataset.codeOpen || '')) { codeUi.openInChat(co.dataset.codeOpen); return; }
    const opt = x.closest('[data-ask-opt]');
    if (opt && S.askDraft) {
      const q = S.askDraft.question;
      S.askDraft.toggle(S.askDraft.page, q.options[Number(opt.dataset.askOpt)]?.label);
      renderMain(false);
      return;
    }
    if (x.closest('[data-ask-other-on]') && S.askDraft) {
      S.askDraft.toggleOther(S.askDraft.page);
      renderMain(false);
      root.querySelector('.chat-ask-other')?.focus();
      return;
    }
    if (x.closest('.chat-ask-other')) return;
    const goProj = x.closest('[data-open-project]');
    if (goProj) { openProject(goProj.dataset.openProject); return; }
    const goBrain = x.closest('[data-open-brain]');
    if (goBrain) { openBrainProject(goBrain.dataset.openBrain); return; }
    const newIn = x.closest('[data-new-in]');
    if (newIn) { newChat(newIn.dataset.newIn); return; }
    const ag = x.closest('[data-art-goto]');
    if (ag) { openArtifact(ag.dataset.artGoto, Number(ag.dataset.artV), ag.dataset.artConv); return; }
    const cat = x.closest('[data-cat]');
    if (cat) {
      setCategory(cat.dataset.cat);
      renderCats(); renderAgentFilter(); renderList(); loadConversations();
      return;
    }
    const sc = x.closest('[data-scope]');
    if (sc) {
      S.scope = sc.dataset.scope; store.set('sb-chat-scope', S.scope);
      renderScope(); refreshLists();
      return;
    }
    const pe = x.closest('[data-project-edit]');
    if (pe) { projectForm(projectById(pe.dataset.projectEdit)); return; }
    const pm = x.closest('[data-project-move]');
    if (pm) { moveProject(projectById(pm.dataset.projectMove)); return; }
    const conv = x.closest('[data-conv]');
    if (conv) { openFromList(conv.dataset.conv, conv.dataset.space || ''); return; }
    const st = x.closest('[data-starter]');
    if (st) {
      const text = (currentAgent()?.starters || [])[Number(st.dataset.starter)];
      if (text) send(text);
      return;
    }
    const br = x.closest('[data-branch]');
    if (br) { const m = findMessage(br.dataset.msg); if (m) switchBranch(m, Number(br.dataset.branch)); return; }
    if (handleShareClick(x, { assist, t, send, S, toast })) return;
    const cf = x.closest('[data-confirm]');
    if (cf) {
      if (S.current) S.current.confirm = null;
      send(t(cf.dataset.confirm === 'yes' ? 'tab.chat.confirm_yes' : 'tab.chat.confirm_no'));
      return;
    }
    const fx = x.closest('[data-file-x]');
    if (fx) { S.files.splice(Number(fx.dataset.fileX), 1); loads.sync(S.files); renderComposer(); return; }
    const code = x.closest('[data-action="copy-code"]');
    if (code) { copyText(code.closest('.md-code')?.querySelector('code')?.textContent || ''); return; }
    if (pf.handleClick(x)) return;
    const unlink = x.closest('.pf-chatbar [data-pf-remove]');
    if (unlink) { unlinkChatFolder(unlink.dataset.pfRemove, unlink.dataset.pfProv); return; }
    const qb = x.closest('[data-quote-id]');
    if (qb) { gotoQuoted(qb.dataset.quoteId); return; }
    const ma = x.closest('[data-msg-act]');
    if (ma) {
      const m = findMessage(ma.dataset.msg);
      if (!m) return;
      const a = ma.dataset.msgAct;
      if (a === 'copy') copyText(m.content || '');
      else if (a === 'reply') startReply(m.id);
      else if (a === 'edit') { S.editing = m.id; renderMain(false); }
      else if (a === 'regen') regenerate();
      else if (a === 'promote') promote(m);
      else if (a === 'save-file' && S.current?.conv) pf.saveAnswer(S.current.conv, m);
      else if (a === 'feedback' && S.current?.conv) openFeedback({ conv: S.current.conv, message: m, assist, errorText });
      return;
    }
    const act = x.closest('[data-act]')?.dataset.act;
    switch (act) {
      case 'reply-cancel': S.reply = null; renderComposer(); root.querySelector('.chat-input')?.focus(); break;
      case 'new': newChat(); break;
      case 'search':
        S.searchOpen = !S.searchOpen; renderSideChrome();
        if (S.searchOpen) { loadCounts(); root.querySelector('.chat-search')?.focus(); }
        else if (S.q) { S.q = ''; root.querySelector('.chat-search').value = ''; loadConversations(); }
        break;
      case 'agent-clear': setAgentFilter([]); break;
      case 'filters-clear':
        setCategory(''); S.archived = false; S.scope = 'all'; renderAgentFilter();
        store.set('sb-chat-scope', 'all');
        root.querySelector('[data-act="archived"]').checked = false;
        renderCats(); renderScope(); refreshLists(); break;
      case 'projects': showView('projects'); break;
      case 'code': showView('code'); break;
      case 'artifacts': showView('artifacts'); break;
      case 'art-more': loadAllArtifacts(true); break;
      case 'model': showView('agents'); break;
      case 'ctx': S.ctxMenu = !S.ctxMenu; renderComposer(); break;
      case 'ctx-condense': condenseNow(); break;
      case 'foot-menu': S.footMenu = !S.footMenu; renderSideChrome(); break;
      case 'head-menu':
        S.headMenu = !S.headMenu; renderHead();
        if (S.headMenu) root.querySelector('.chat-head-menu [role="menuitem"]')?.focus();
        break;
      case 'ask-cancel':
        if (S.askDraft) S.askHidden.add(S.askDraft.ask.id);
        renderMain(false); break;
      case 'ask-open': S.askHidden.clear(); renderMain(true); break;
      case 'ask-next': if (S.askDraft?.next()) renderMain(false); break;
      case 'ask-prev': if (S.askDraft?.prev()) renderMain(false); break;
      case 'timer-pause': timerAction(x, 'pause'); break;
      case 'timer-resume': timerAction(x, 'resume'); break;
      case 'timer-add': timerAction(x, 'add'); break;
      case 'timer-cancel': timerAction(x, 'cancel'); break;
      case 'side-open': openSide(); break;
      case 'side-close': dismissSide(); break;
      case 'retry': boot(); break;
      case 'relogin': location.reload(); break;
      case 'regenerate-last': regenerate(); break;
      case 'more': loadConversations(true); break;
      case 'earlier': loadEarlier(); break;
      case 'project-new': S.footMenu = false; renderSideChrome();
        projectForm(null);
        break;
      case 'visibility': {
        const wm = SC.convSpaceMeta(S.current?.conv);
        if (wm) patchConversation({ visibility: wm.private ? 'project' : 'private' });
        break;
      }
      case 'show-thinking': toggleThinking(); break;
      case 'agents': showView('agents'); break;
      case 'auto-mcp':
        S.footMenu = false;
        studioUi.show('sources');
        showView('studio');
        break;
      case 'auto-skills':                 // SPEC §42: the person's skills
        S.footMenu = false;
        studioUi.show('skills');
        showView('studio');
        break;
      case 'studio': showView('studio'); break;
      case 'auto-agenda':
        S.footMenu = false; renderSideChrome();
        openAgendaPanel({ errorText, openConversation: id => openConversation(id) });
        break;
      case 'trash':                       // SPEC §74: chats (and, in a work space, tickets)
        S.footMenu = false; renderSideChrome();
        openTrashPanel({ errorText, space: viewSpace(), onChange: () => { loadConversations(); loadCounts(); loadProjects(); } });
        break;
      case 'auto-schedules':
        closeSide();
        openSchedulesPanel({ errorText, openConversation: id => openConversation(id) });
        break;
      case 'rename': renameConversation(); break;
      case 'move': moveConversation(); break;
      case 'chat-files': chatFilesModal(); break;
      case 'link-folder': S.plusMenu = false; renderComposer(); linkChatFolder(); break;
      case 'export': exportConversation(); break;
      case 'delete': deleteConversation(); break;
      case 'pin': patchConversation({ pinned: !S.current?.conv?.pinned }); break;
      case 'archive': patchConversation({ archived: !S.current?.conv?.archived }); break;
      case 'attach': S.plusMenu = false; renderComposer(); root.querySelector('.chat-file')?.click(); break;
      case 'deep-research':
        S.deepResearch = !S.deepResearch; S.plusMenu = false;
        if (S.deepResearch) { S.imageMode = false; S.secondArmed = ''; }
        renderComposer(); break;
      // SPEC §722: the «+» menu, the model picker and the second opinion armed as a pill
      case 'plus': S.plusMenu = !S.plusMenu; S.pickScreen = ''; renderComposer(); break;
      case 'pop-close': S.plusMenu = false; S.pickScreen = ''; renderComposer(); break;
      case 'second-open': S.plusMenu = false; S.pickScreen = 'second'; renderComposer(); break;
      case 'second-pick':
        S.secondArmed = x.closest('[data-key]')?.dataset.key || ''; S.pickScreen = '';
        if (S.secondArmed) { S.deepResearch = false; S.imageMode = false; }
        renderComposer(); root.querySelector('.chat-input')?.focus(); break;
      case 'second-off': S.secondArmed = ''; renderComposer(); break;
      case 'pick-open': S.pickScreen = S.pickScreen === 'model' ? '' : 'model'; S.plusMenu = false; renderComposer(); break;
      case 'model-more': S.moreModels = !S.moreModels; renderComposer(); break;
      case 'model-back': S.pickScreen = 'model'; renderComposer(); break;
      case 'model-pin': togglePinnedModel(x.closest('[data-key]')?.dataset.key || ''); break;
      case 'model-pick': {
        const o = pickOption(S.models || [], x.closest('[data-key]')?.dataset.key || '');
        S.modelChoice = o ? o.key : ''; S.pickScreen = '';
        if (o && o.paid) toast(o.costNote || t('tab.chat.models.confirm_note'));
        renderComposer(); break;
      }
      case 'image-mode':
        if (!S.imageOffer) break;
        S.imageMode = !S.imageMode; S.plusMenu = false;
        if (S.imageMode) { S.deepResearch = false; S.secondArmed = ''; }
        renderComposer();
        root.querySelector('.chat-input')?.focus();
        break;
      case 'dictate': toggleDictation(); break;
      case 'stop': if (codeView()) codeUi.embedAbort(); else stop(); break;
      case 'code-page': showView('code'); break;
      case 'code-reopen': codeUi.reopen(); break;
      case 'edit-cancel': S.editing = null; renderMain(false); break;
      default: break;
    }
  });

  // the voice overlay (js/voice-chat.js) opens/closes: the composer's orb shows it
  window.addEventListener('eri-voice-chat', e => {
    S.voiceOpen = !!(e.detail && e.detail.open);
    root?.querySelector('.chat-send:not(.chat-stop)')?.classList.toggle('chat-send--voice', S.voiceOpen);
  });

  // SPEC §312.5b: animations pause while the tab is hidden
  document.addEventListener('visibilitychange', () => document.documentElement.toggleAttribute('data-tab-hidden', document.hidden));

  // Timeline rows remember being open across the live re-renders (SPEC §23).
  root.addEventListener('toggle', e => {
    const d = e.target;
    if (!(d instanceof HTMLElement) || !d.dataset.stepKey) return;
    if (d.open) S.openSteps.add(d.dataset.stepKey); else S.openSteps.delete(d.dataset.stepKey);
  }, true);
  root.addEventListener('change', e => {
    if (e.target.matches('[data-act="effort-slide"], [data-act="style-slide"]')) {
      // the model picker's sliders (pick-sliders.js): the step's option id, what the rows carried before; the sheet stays open
      const o = sliderOption(e.target);
      if (o !== null) {
        if (e.target.dataset.act === 'effort-slide') { S.reason = RS.pickReason(o); saveReason(S.current?.conv?.id); }
        else { const n = Number(o); if (Number.isInteger(n)) { S.style = n; if (S.current?.conv?.id) patchConversation({ style: n }); } }
      }
      const which = e.target.dataset.ss;
      renderComposer();
      root.querySelector(`[data-ss="${which}"]`)?.focus();
    } else if (e.target.matches('[data-act="archived"]')) {
      S.archived = e.target.checked; refreshLists();
    } else if (e.target.matches('.chat-file')) {
      addFiles(e.target.files); e.target.value = '';
    } else if (e.target.matches('[data-gal-resume]')) {
      S.galResume = e.target.checked; store.set('sb-chat-agent-resume', S.galResume ? '1' : '0');
    } else if (e.target.matches('[data-second-pick]')) {
      const m = e.target.value;
      e.target.value = '';
      if (m) askSecondOpinion(m);
    }
  });
  // the image model menu announces a pick (the chat's model picker is composer-menus.js, SPEC §722)
  root.addEventListener('mmenu-pick', e => {
    if (e.detail.attr === 'image') { S.imageModel = IM.chosenModel(S.imageOffer, e.detail.key); return; }
  });

  root.addEventListener('input', e => {
    if (e.target.matches('.chat-search')) {
      S.q = e.target.value;
      clearTimeout(searchTimer);
      setSearchTimer(setTimeout(() => loadConversations(), 300));
    } else if (e.target.matches('.chat-gal-search')) {
      S.galQuery = e.target.value;
      renderGalleryBody(root.querySelector('.chat-gal-body'));
    } else if (e.target.matches('.chat-input')) { autosize(e.target); updateSendLook(e.target.value); }
    else if (e.target.matches('.chat-ask-other') && S.askDraft) {
      const was = S.askDraft.otherOn[S.askDraft.page];
      S.askDraft.setOther(S.askDraft.page, e.target.value);
      // reflect «Other» turning on without re-rendering under the caret
      if (!was && S.askDraft.otherOn[S.askDraft.page]) {
        const box = e.target.closest('.chat-ask-opt');
        box?.classList.add('on');
        const radio = box?.querySelector('[data-ask-other-on]');
        if (radio) radio.checked = true;
        root.querySelectorAll('.chat-ask-opt:not(.chat-ask-opt--other)').forEach(l => {
          if (!S.askDraft.question.multi) { l.classList.remove('on'); l.querySelector('input').checked = false; }
        });
      }
    }
  });

  root.addEventListener('keydown', e => {
    if (e.key === 'Escape' && S.galMenu) {
      const id = S.galMenu;
      S.galMenu = null; renderPage();
      root.querySelector(`[data-gal-menu="${CSS.escape(id)}"]`)?.focus();
      return;
    }
    if (e.key === 'Escape' && (S.modelMenu || S.footMenu || S.headMenu)) {
      S.modelMenu = false; S.footMenu = false; S.headMenu = false; renderHead(); renderSideChrome();
      return;
    }
    if (e.key === 'Escape' && S.reply && e.target.matches('.chat-input')) {
      S.reply = null; renderComposer(); root.querySelector('.chat-input')?.focus();
      return;
    }
    if (e.key === 'r' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.isComposing
        && !e.target.matches('input, textarea, select, [contenteditable]')) {
      const id = e.target.closest?.('.chat-msg[data-id]')?.dataset.id;
      if (id) { e.preventDefault(); startReply(id); return; }
    }
    if (e.key === 'Enter' && e.target.matches('.chat-ask-other')) {
      e.preventDefault();
      if (S.askDraft?.isLast) sendAskAnswer(); else if (S.askDraft?.next()) renderMain(false);
      return;
    }
    if (e.key === 'Escape' && (S.plusMenu || S.pickScreen)) { S.plusMenu = false; S.pickScreen = ''; renderComposer(); }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing
        && (e.target.matches('.chat-input') || e.target.matches('.chat-edit-input'))) {
      e.preventDefault();
      e.target.closest('form')?.requestSubmit();
    } else if (e.key === 'Escape' && S.editing && e.target.matches('.chat-edit-input')) {
      S.editing = null; renderMain(false);
    }
  });

  root.addEventListener('submit', e => {
    e.preventDefault();
    const f = e.target;
    if (f.matches('.chat-ask')) { sendAskAnswer(); return; }
    if (f.matches('.chat-composer')) {
      const ta = f.querySelector('.chat-input');
      const text = ta.value;
      // SPEC §91: a Code conversation — the message goes to its session (a steer while it works)
      if (codeView()) {
        if (!text.trim()) return;
        ta.value = '';
        codeUi.embedSend(text);
        return;
      }
      if (S.turn && !S.turn.done) return;
      // SPEC §722: an armed second opinion runs on send (the field is not part of it)
      if (S.secondArmed && secondModels().length) { askSecondOpinion(S.secondArmed); return; }
      if (S.files.length && !loads.allReady(S.files)) return;      // SPEC §894.3: still reading, or unreadable
      if (!text.trim() && !S.files.length) {
        // the idle orb (empty field) is the voice entry point: only a click on the button, never Enter on an empty field
        if (e.submitter && e.submitter.classList.contains('chat-send') && !S.current?.conv?.read_only) openVoice();
        return;
      }
      ta.value = '';
      if (S.current) { S.current.confirm = null; S.current.lastError = null; }
      send(text);
    } else if (f.matches('.chat-edit')) {
      const m = findMessage(f.dataset.edit);
      const text = f.querySelector('textarea').value;
      if (!m || !text.trim()) return;
      if (S.current) S.current.lastError = null;
      send(text, { kind: 'edit', edit: { parent: editParent(m), editedId: m.id } });
    }
  });

  // drag & drop anywhere on the conversation
  const main = root.querySelector('.chat-main');
  const drop = root.querySelector('.chat-drop');
  let depth = 0;
  const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
  main.addEventListener('dragenter', e => {
    if (!hasFiles(e) || S.current?.conv?.read_only || codeView()) return;
    e.preventDefault(); depth++; drop.hidden = false;
  });
  main.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault(); });
  main.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
  main.addEventListener('drop', e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; drop.hidden = true;
    if (!S.current?.conv?.read_only && !codeView()) addFiles(e.dataTransfer.files);
  });
  // paste images/files into the composer
  main.addEventListener('paste', e => {
    const files = Array.from(e.clipboardData?.files || []);
    if (files.length && e.target.matches('.chat-input')) { e.preventDefault(); addFiles(files); }
  });
}
