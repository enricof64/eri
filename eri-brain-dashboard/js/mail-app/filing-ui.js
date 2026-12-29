// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), «file this attachment into ERI Files» in the reading pane (SPEC §941.3.8). ERI proposes, the person
 * approves with one tap; nothing here saves by itself. `filingHtml` is a pure builder; `createFiling` owns the panels of the open
 * message (one per message with attachments), loads proposals only when the person asks, and talks only to `source.filing`.
 * Folder names, file names and a model's reason are DATA: they only go through `escHtml`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { sizeLabel } from '../mail/model.js';
import { actionsFor, confLevel, normProposal, pathLabel, pickerFolders, reasonKind } from '../mail/filing-model.js';
import { errorKind } from './states.js';

const MASK = '••••••';
const cssEsc = s => (typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(s) : String(s).replace(/[^\w-]/g, '\\$&'));

function reasonHtml(h, r) {
  const k = reasonKind(r);
  return escHtml(k === 'text' ? r : h.t(`mail.app.file.reason.${k}`));
}

function suggestionHtml(h, p, s, primary) {
  const lvl = confLevel(s.confidence);
  const btnHtml = `<button type="button" class="ma-btn${primary ? ' ma-btn-primary' : ''}" data-filing="approve" data-pid="${escHtml(p.id)}" data-folder="${escHtml(s.uid)}">${icon('folder_open')}<span>${escHtml(h.t('mail.app.file.save_to', { path: pathLabel(s) }))}</span></button>`;
  const noteHtml = `<span class="ma-muted ma-fconf" data-level="${escHtml(lvl)}">${escHtml(h.t(`mail.app.file.conf.${lvl}`))} · ${escHtml(String(Math.round(s.confidence * 100)))}% · ${reasonHtml(h, s.reason)}</span>`;
  return `<div class="ma-fsug">${btnHtml}${noteHtml}</div>`;
}

function cardHtml(h, p, ctx) {
  const name = ctx.hidden ? MASK : p.attachment.name;
  const headHtml = `<div class="ma-fhead">${icon('attach_file')}<span class="ma-att-name">${escHtml(name)}</span><span class="ma-att-size">${escHtml(sizeLabel(p.attachment.size))}</span></div>`;
  const busy = ctx.busy && ctx.busy.has(p.id);
  if (p.state === 'saved') {
    const where = p.saved ? [p.saved.space, p.saved.name].filter(Boolean).join(' / ') : '';
    return `<div class="ma-fcard" data-pid="${escHtml(p.id)}">${headHtml}<p class="ma-fok" role="status">${icon('check_circle')}<span>${escHtml(h.t('mail.app.file.saved', { where: ctx.hidden ? MASK : where }))}</span></p>` +
      `<div class="ma-fbtns"><button type="button" class="ma-btn" data-filing="undo" data-pid="${escHtml(p.id)}"${busy ? ' disabled' : ''}>${escHtml(h.t('mail.app.file.undo'))}</button></div></div>`;
  }
  if (p.state === 'dismissed' || p.state === 'undone') {
    return `<div class="ma-fcard" data-pid="${escHtml(p.id)}">${headHtml}<p class="ma-muted">${escHtml(h.t(`mail.app.file.state.${p.state}`))}</p>` +
      `<div class="ma-fbtns"><button type="button" class="ma-btn" data-filing="propose">${escHtml(h.t('mail.app.file.again'))}</button></div></div>`;
  }
  const acts = actionsFor(p);
  const sugsHtml = p.suggestions.map((s, i) => suggestionHtml(h, p, s, i === 0)).join('');
  const weakHtml = p.classifier === 'unavailable' ? `<p class="ma-muted">${escHtml(h.t('mail.app.file.weak'))}</p>` : '';
  const noneHtml = p.suggestions.length ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.file.none'))}</p>`;
  const sensHtml = p.sensitive !== 'none' ? `<p class="ma-muted" role="note">${icon('lock')}<span>${escHtml(h.t('mail.app.file.sensitive', { kind: h.t(`mail.app.file.kind.${p.sensitive}`) }))}</span></p>` : '';
  let otherHtml = '';
  if (acts.includes('other')) {
    if (ctx.pick && ctx.pick.has(p.id)) {
      const optsHtml = ctx.tree ? pickerFolders(ctx.tree, p.sensitive).map(f => `<option value="${escHtml(f.uid)}">${escHtml(f.label)}</option>`).join('') : '';
      otherHtml = ctx.tree ? `<div class="ma-fpick"><label class="ma-sr" for="ma-fpick-${escHtml(p.id)}">${escHtml(h.t('mail.app.file.other'))}</label><select id="ma-fpick-${escHtml(p.id)}" data-filing-pick="${escHtml(p.id)}">${optsHtml}</select>` +
        `<button type="button" class="ma-btn" data-filing="approve-picked" data-pid="${escHtml(p.id)}"${opts ? '' : ' disabled'}>${escHtml(h.t('mail.app.file.save'))}</button></div>` : `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.loading'))}</p>`;
    } else otherHtml = `<button type="button" class="ma-btn ma-ghost" data-filing="other" data-pid="${escHtml(p.id)}">${escHtml(h.t('mail.app.file.other'))}</button>`;
  }
  const dismissHtml = `<button type="button" class="ma-btn ma-ghost" data-filing="dismiss" data-pid="${escHtml(p.id)}">${escHtml(h.t('mail.app.file.not_now'))}</button>`;
  return `<div class="ma-fcard" data-pid="${escHtml(p.id)}"${busy ? ' aria-busy="true"' : ''}>${headHtml}${sensHtml}${weakHtml}${sugsHtml}${noneHtml}<div class="ma-fbtns">${otherHtml}${dismissHtml}</div></div>`;
}

/** The panel of one message. `st`: { phase: idle|loading|done|error, items, skipped, busy:Set, pick:Set, tree, error }. */
export function filingHtml(h, st, ctx = {}) {
  if (st.auto && st.phase === 'done' && !(st.items || []).length) return '';        // opened on its own and nothing relevant: say nothing
  if (st.auto && st.phase === 'loading') return '';
  const titleHtml = `<h3>${icon('folder_open')}<span>${escHtml(h.t('mail.app.file.title'))}</span></h3>`;
  let bodyHtml;
  if (st.phase === 'loading') bodyHtml = `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.file.loading'))}</p>`;
  else if (st.phase === 'error') bodyHtml = `<p class="ma-msg-error" role="alert">${escHtml(h.t(`mail.app.file.err.${st.error === 'forbidden' || st.error === 'offline' ? st.error : 'generic'}`))}</p><button type="button" class="ma-btn" data-filing="propose">${escHtml(h.t('mail.app.file.again'))}</button>`;
  else if (st.phase === 'done') {
    const cards = (st.items || []).map(p => cardHtml(h, p, { ...ctx, busy: st.busy, pick: st.pick, tree: st.tree })).join('');
    bodyHtml = cards || `<p class="ma-muted">${escHtml(h.t('mail.app.file.nothing'))}</p>`;
  } else bodyHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.file.intro'))}</p><button type="button" class="ma-btn" data-filing="propose">${icon('auto_awesome')}<span>${escHtml(h.t('mail.app.file.find'))}</span></button>`;
  return `<section class="ma-filing" aria-label="${escHtml(h.t('mail.app.file.title'))}">${titleHtml}${bodyHtml}<p class="ma-muted ma-fnote">${escHtml(h.t('mail.app.file.note'))}</p></section>`;
}

/** The empty slot reading.js leaves under a message's attachments; the controller fills it. */
export function filingSlotHtml(m) {
  return `<div class="ma-filing-slot" data-filing-slot="${escHtml(m.id)}" data-mailbox="${escHtml(m.mailbox || '')}"></div>`;
}

export function createFiling(host, d) {
  const { source, h } = d;
  const panels = new Map();                               // message id -> state
  let tree = null;
  const slotOf = mid => host.querySelector(`[data-filing-slot="${cssEsc(mid)}"]`);
  const paint = mid => {
    const slot = slotOf(mid);
    const st = panels.get(mid);
    if (slot && st) slot.innerHTML = filingHtml(h, { ...st, tree }, { hidden: d.hidden() });
  };
  const fresh = () => ({ phase: 'idle', items: [], busy: new Set(), pick: new Set(), error: '' });
  const find = mid => panels.get(mid) || panels.set(mid, fresh()).get(mid);

  async function propose(mid, mailbox, auto = false) {
    const st = find(mid);
    st.phase = 'loading'; st.error = ''; paint(mid);
    try { const r = await source.filing.propose(mailbox, mid); st.items = (r.items || []).map(normProposal); st.phase = 'done'; }
    catch (e) { st.phase = auto ? 'idle' : 'error'; st.error = errorKind(e); }          // an automatic ask that fails leaves the manual button, never an alarm
    st.auto = !!auto;
    paint(mid);
  }
  async function act(mid, mailbox, pid, action, folder) {
    const st = find(mid);
    const p = st.items.find(x => x.id === pid);
    if (!p || (action === 'approve' && p.state !== 'proposed') || (action === 'undo' && p.state !== 'saved')) return;       // a button of an old card never saves
    st.busy.add(pid); paint(mid);
    try {
      const r = normProposal(await source.filing.act(mailbox, pid, action, { nonce: p.nonce, ...(folder ? { folder } : {}) }));
      st.items = st.items.map(x => (x.id === pid ? { ...r, suggestions: r.suggestions.length ? r.suggestions : x.suggestions } : x));
      if (action === 'approve') d.toast(h.t('mail.app.file.toast_saved'));
    } catch (e) { d.toast(h.t(errorKind(e) === 'forbidden' ? 'mail.app.file.err.forbidden' : 'mail.app.file.err.generic')); }
    st.busy.delete(pid); paint(mid);
  }
  async function loadTree() {
    if (tree) return;
    try { tree = (await source.filing.tree(false)).folders || []; } catch { tree = []; }
  }

  host.addEventListener('click', e => {
    const el = e.target.closest('[data-filing]');
    const slot = e.target.closest('[data-filing-slot]');
    if (!el || !slot) return;
    const mid = slot.dataset.filingSlot, mailbox = slot.dataset.mailbox, pid = el.dataset.pid || '';
    const k = el.dataset.filing;
    if (k === 'propose') propose(mid, mailbox);
    else if (k === 'approve') act(mid, mailbox, pid, 'approve', el.dataset.folder);
    else if (k === 'approve-picked') { const sel = slot.querySelector(`[data-filing-pick="${cssEsc(pid)}"]`); if (sel && sel.value) act(mid, mailbox, pid, 'approve', sel.value); }
    else if (k === 'dismiss') act(mid, mailbox, pid, 'dismiss');
    else if (k === 'undo') act(mid, mailbox, pid, 'undo');
    else if (k === 'other') { const st = find(mid); st.pick.add(pid); paint(mid); loadTree().then(() => paint(mid)); }
  });

  return {
    /** Called after the reading pane was painted: the slots are new elements, so draw what each message already has. */
    mount() {
      host.querySelectorAll('[data-filing-slot]').forEach(s => {
        const mid = s.dataset.filingSlot, st = find(mid);
        paint(mid);
        // opening a message with attachments asks the server once; the server proposes only for relevant mail and attachments
        if (d.auto && st.phase === 'idle' && !st.tried && !d.hidden()) { st.tried = true; propose(mid, s.dataset.mailbox, true); }
      });
    },
    forget() { panels.clear(); tree = null; },
    state: panels,
  };
}
