// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the reading pane. Pure builders. Message text is DATA: it only goes through `escHtml`, links are
 * built from validated segments (real host shown), the formatted original is a fully sandboxed frame loaded by `src`
 * from the server's sanitised document (never `srcdoc`), remote content stays blocked until the person says otherwise.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { dateLabel, senderLabel, sizeLabel, linkSegments, isRisky, previewable, hasQuoteNote } from '../mail/model.js';
import { attachmentUrl } from '../mail/client.js';
import { addrHost, siteOf } from './links.js';
import { explainHtml } from './explain.js';
import { filingSlotHtml } from './filing-ui.js';
import { inviteHtml } from './invite.js';
import { unsubHtml } from './unsub-ui.js';
import { senderCardHtml, keyOf } from './sender-card.js';
import { signalsHtml } from './signals.js';
import { cleanText } from '../mail/safe-text.js';
import { auditSteps, AUDIT_REASONS } from '../mail/agents-model.js';

const MASK = '••••••';
const QUOTE_NOTE = /\[quoted text omitted: (\d+) lines\]/;
const QUOTE_HEAD = /^On .{3,120} wrote:\s*$/m;

export function emptyReadingHtml(h) {
  return `<div class="ma-read-empty">${icon('mail')}<p>${escHtml(h.t('mail.app.read.none'))}</p></div>`;
}

/** Plain text → markup: links show their REAL host; a link is a button-like anchor the page intercepts for the safety popover. */
export function textHtml(h, text, sender) {
  const segs = linkSegments(text);
  return segs.map(s => {
    if (!s.url) return escHtml(s.text);
    return `<a class="ma-link" href="${escHtml(s.url)}" data-link="${escHtml(s.url)}" data-from="${escHtml(sender || '')}" rel="noopener noreferrer" title="${escHtml(s.url)}">${escHtml(s.label)}</a>`;
  }).join('');
}

/** The cleaned text with the cleaner's «quoted text omitted» note turned into a button, and a full quote into a fold. */
export function bodyTextHtml(h, m, ctx) {
  const raw = String(m.text || '');
  const sender = (m.from && m.from.addr) || '';
  const note = QUOTE_NOTE.exec(raw);
  if (note) {
    const before = raw.slice(0, note.index), after = raw.slice(note.index + note[0].length);
    const btnHtml = `<button type="button" class="ma-fold" data-quotes="${escHtml(m.id)}" aria-expanded="false">${icon('more_horiz')}<span>${escHtml(h.t('mail.app.read.show_quoted', { n: Number(note[1]) }))}</span></button>`;
    const beforeHtml = textHtml(h, before, sender);
    const afterHtml = textHtml(h, after, sender);
    return `<pre class="ma-text">${beforeHtml}</pre>${btnHtml}<pre class="ma-text">${afterHtml}</pre>`;
  }
  const q = QUOTE_HEAD.exec(raw);
  if (q) {
    const lines = raw.slice(q.index).split('\n').length;
    const quotedBodyHtml = textHtml(h, raw.slice(q.index), sender);
    const mainHtml = textHtml(h, raw.slice(0, q.index).trimEnd(), sender);
    const quotedHtml = `<details class="ma-quote"><summary>${escHtml(h.t('mail.app.read.quoted', { n: lines }))}</summary><pre class="ma-text">${quotedBodyHtml}</pre></details>`;
    return `<pre class="ma-text">${mainHtml}</pre>${quotedHtml}`;
  }
  const plainHtml = textHtml(h, raw, sender);
  return `<pre class="ma-text">${plainHtml}</pre>`;
}

export function scanBadgeHtml(h, scan, name) {
  const s = ['clean', 'scanning', 'blocked', 'on_request'].includes(scan) ? scan : 'on_request';     // the server does not always say: the gate scans when the file is asked for
  const ic = s === 'clean' ? 'verified_user' : s === 'blocked' ? 'block' : s === 'on_request' ? 'shield' : 'progress_activity';
  return `<span class="ma-scan ma-scan-${escHtml(s)}" role="status">${icon(ic)}<span>${escHtml(h.t(`mail.app.scan.${s}`))}</span><span class="ma-sr">${escHtml(name || '')}</span></span>`;
}

export function attachmentHtml(h, m, a, ctx) {
  const risky = isRisky(a.name);
  const scan = a.scan || 'on_request';
  const blocked = scan === 'blocked';
  const name = ctx.hidden ? MASK : a.name;
  const dlHtml = blocked ? '' : `<a class="ma-btn" href="${escHtml(attachmentUrl(m.mailbox || ctx.mailbox, m.id, a.id, 'download'))}" download rel="noopener noreferrer"${risky ? ` data-risky="${escHtml(a.name)}" data-risky-m="${escHtml(m.id)}" data-risky-a="${escHtml(a.id)}"` : ''}>${icon('download')}<span>${escHtml(h.t('mail.app.read.download'))}</span></a>`;
  const pvHtml = !blocked && scan !== 'scanning' && previewable(a) ? `<a class="ma-btn" href="${escHtml(attachmentUrl(m.mailbox || ctx.mailbox, m.id, a.id, 'preview'))}" target="_blank" rel="noopener noreferrer">${icon('open_in_new')}<span>${escHtml(h.t('mail.app.read.preview'))}</span></a>` : '';
  const whyHtml = blocked ? `<p class="ma-att-why">${escHtml(h.t('mail.app.scan.blocked_why'))}</p>` : (risky ? `<p class="ma-att-why">${escHtml(h.t('mail.app.read.risky'))}</p>` : '');
  const badgeHtml = scanBadgeHtml(h, scan, '');
  return `<li class="ma-att${blocked ? ' ma-att-blocked' : ''}">${icon('attach_file')}<div class="ma-att-main"><span class="ma-att-name">${escHtml(name)}</span><span class="ma-att-size">${escHtml(sizeLabel(a.size))}</span>${whyHtml}</div>${badgeHtml}<span class="ma-att-btns">${pvHtml}${dlHtml}</span></li>`;
}

/** The banner of blocked remote content, with the two choices. The choices need the image proxy: without it they say so. */
export function remoteBannerHtml(h, m, ctx) {
  if (!(m.remote_blocked > 0)) return '';
  const site = siteOf(addrHost(m.from && m.from.addr));
  const state = ctx.remote.always.has(site) ? 'always' : ctx.remote.once.has(m.id) ? 'once' : 'blocked';
  if (state !== 'blocked') return `<div class="ma-banner ma-banner-ok" role="status">${icon('visibility')}<span>${escHtml(h.t(`mail.app.remote.state.${state}`))}</span><button type="button" class="ma-btn" data-remote="reset" data-mid="${escHtml(m.id)}">${escHtml(h.t('mail.app.remote.block_again'))}</button></div>`;
  const offHtml = ctx.caps.remoteProxy ? '' : ' aria-disabled="true"';
  const noProxyHtml = ctx.caps.remoteProxy ? '' : `<span class="ma-muted">${escHtml(h.t('mail.app.remote.no_proxy'))}</span>`;
  return `<div class="ma-banner" role="status">${icon('shield')}<span>${escHtml(h.t('mail.app.remote.blocked', { n: Number(m.remote_blocked) }))}</span>` +
    `<button type="button" class="ma-btn" data-remote="once" data-mid="${escHtml(m.id)}"${offHtml}>${escHtml(h.t('mail.app.remote.once'))}</button>` +
    `<button type="button" class="ma-btn" data-remote="always" data-mid="${escHtml(m.id)}"${offHtml}>${escHtml(h.t('mail.app.remote.always'))}</button>` +
    `${noProxyHtml}</div>`;
}

function verifiedHtml(h, m) {
  const a = m.auth || {};
  if (!a.spf && !a.dkim) return '';
  const ok = a.spf === 'pass' && a.dkim === 'pass';
  return `<span class="ma-verify ${ok ? 'ma-verify-ok' : 'ma-verify-bad'}">${icon(ok ? 'verified_user' : 'warning')}<span>${escHtml(h.t(ok ? 'mail.app.read.verified' : 'mail.app.read.unverified'))}</span></span>`;
}

/** «Received 3 Dec, 10:12» when the message reached the mailbox more than 30 minutes away from the date its sender wrote, else ''. */
export function receivedNote(h, m, ctx) {
  const arrived = new Date(m.date).getTime(), sent = new Date(m.sent_at || '').getTime();
  if (!Number.isFinite(arrived) || !Number.isFinite(sent) || Math.abs(arrived - sent) <= 30 * 60 * 1000) return '';
  return h.t('mail.app.read.received', { when: dateLabel(m.date, ctx.now, ctx.lang) });
}

/**
 * «What the agent did» under a message of an agent's mailbox: a few short steps (read → seen as → sender → spam verdict → decision), the one-line
 * reason, what the mail was about and what the agent answered, and a link to its reply in the same conversation. The server gives codes and
 * short texts, never the model's reasoning; «hide» masks the two free texts. Nothing here can change a mailbox.
 */
export function auditHtml(h, a, ctx) {
  if (!a) return '';
  const stepsHtml = auditSteps(a).map(st => `<li>${escHtml(h.t(`mail.app.${st.key}`, st.vars || {}))}</li>`).join('');
  const code = String(a.reason_code || '');
  const why = a.handled === false ? '' : (AUDIT_REASONS.includes(code) ? h.t(`mail.app.ag.audit.reason.${code}`) : cleanText(a.reason || ''));
  const whyHtml = why ? `<p><b>${escHtml(h.t('mail.app.ag.audit.why'))}:</b> ${escHtml(why)}</p>` : '';
  const askedHtml = a.summary ? `<p><b>${escHtml(h.t('mail.app.ag.audit.asked'))}:</b> ${escHtml(ctx.hidden ? MASK : cleanText(a.summary))}</p>` : '';
  const ansHtml = a.answered ? `<p><b>${escHtml(h.t('mail.app.ag.audit.answered'))}:</b> ${escHtml(ctx.hidden ? MASK : cleanText(a.answered))}</p>` : '';
  const linkHtml = a.reply_id ? `<button type="button" class="ma-btn" data-audit-open="${escHtml(a.reply_id)}">${icon('open_in_new')}<span>${escHtml(h.t('mail.app.ag.audit.open_reply'))}</span></button>` : '';
  const needHtml = a.needs_you ? ` <span class="ma-tag ma-tag-warn">${escHtml(h.t('mail.app.ag.audit.needs_you'))}</span>` : '';
  return `<section class="ma-audit" aria-label="${escHtml(h.t('mail.app.ag.audit.title'))}"><h3>${icon('smart_toy')}<span>${escHtml(h.t('mail.app.ag.audit.title'))}</span>${needHtml}</h3>` +
    `<ol class="ma-audit-steps">${stepsHtml}</ol>${whyHtml}${askedHtml}${ansHtml}${linkHtml}</section>`;
}

function messageHtml(h, m, open, ctx) {
  const from = ctx.hidden ? MASK : (senderLabel(m) || h.t('mail.app.no_sender'));
  const addr = ctx.hidden ? '' : cleanText((m.from && m.from.addr) || '');
  const headHtml = `<button type="button" class="ma-mhead" data-expand="${escHtml(m.id)}" aria-expanded="${String(open)}"><span class="ma-mfrom">${escHtml(from)}</span><time datetime="${escHtml(m.date)}">${escHtml(dateLabel(m.date, ctx.now, ctx.lang))}</time>${open ? '' : `<span class="ma-msnip">${escHtml(ctx.hidden ? '' : (m.snippet || ''))}</span>`}</button>`;
  if (!open) return `<article class="ma-msg-item" data-mid="${escHtml(m.id)}">${headHtml}</article>`;
  const orig = ctx.viewMode[m.id] === 'original' && m.has_html;
  const toggleHtml = m.has_html ? `<div class="ma-seg" role="group" aria-label="${escHtml(h.t('mail.app.read.view'))}"><button type="button" data-viewmode="text" data-mid="${escHtml(m.id)}" aria-pressed="${String(!orig)}">${escHtml(h.t('mail.app.read.clean'))}</button><button type="button" data-viewmode="original" data-mid="${escHtml(m.id)}" aria-pressed="${String(orig)}">${escHtml(h.t('mail.app.read.original'))}</button></div>` : '';
  const frameHtml = orig ? `<iframe class="ma-frame" sandbox="" referrerpolicy="no-referrer" title="${escHtml(h.t('mail.app.read.original'))}" src="${escHtml(ctx.htmlUrl(m.mailbox || ctx.mailbox, m.id))}" loading="lazy"></iframe>` : '';
  const textPartHtml = orig ? frameHtml : (ctx.hidden ? `<pre class="ma-text">${escHtml(MASK)}</pre>` : bodyTextHtml(h, m, ctx));
  const attRowsHtml = (m.attachments || []).map(a => attachmentHtml(h, m, a, ctx)).join('');
  const slotHtml = (m.attachments || []).length && ctx.caps && ctx.caps.filing && !ctx.hidden ? filingSlotHtml({ id: m.id, mailbox: m.mailbox || ctx.mailbox }) : '';
  const attsHtml = (m.attachments || []).length ? `<ul class="ma-atts" aria-label="${escHtml(h.t('mail.app.read.attachments'))}">${attRowsHtml}</ul>${slotHtml}` : '';
  const to = ctx.hidden ? '' : (m.to || []).map(cleanText).join(', ');
  const bannerHtml = remoteBannerHtml(h, m, ctx);
  const inviteCardHtml = ctx.hidden ? '' : inviteHtml(h, ctx.invites && ctx.invites[m.id], { ...ctx, mid: m.id, answer: ctx.answers && ctx.answers[m.id], answerOn: !!(ctx.caps && ctx.caps.inviteAnswers) });
  const cardHtml = ctx.hidden ? '' : senderCardHtml(h, ctx.cards && ctx.cards[keyOf(m.from && m.from.addr)]);
  const unsubBlockHtml = ctx.hidden ? '' : unsubHtml(h, m, { unsubOn: !!(ctx.caps && ctx.caps.unsubscribe), unsubs: ctx.unsubs });
  const sigHtml = ctx.hidden ? '' : signalsHtml(h, ctx.signals && ctx.signals[m.id]);
  const verifyHtml = verifiedHtml(h, m);
  const recv = receivedNote(h, m, ctx);
  const recvHtml = recv ? `<span class="ma-muted" data-received>${escHtml(recv)}</span>` : '';
  const auditBlockHtml = ctx.audit ? auditHtml(h, ctx.audit[m.id], ctx) : '';
  return `<article class="ma-msg-item ma-open" data-mid="${escHtml(m.id)}">${headHtml}` +
    `<div class="ma-mmeta"><span class="ma-muted">${escHtml(h.t('mail.app.read.from_to', { from: addr, to }))}</span>${recvHtml}${verifyHtml}${toggleHtml}</div>` +
    `${cardHtml}${sigHtml}${unsubBlockHtml}<div class="ma-mbody">${inviteCardHtml}${bannerHtml}${textPartHtml}${attsHtml}</div>${auditBlockHtml}</article>`;
}

const KIND_ICON = { task: 'task_alt', event: 'event', document: 'description', order: 'description' };

export function extractionsHtml(h, list, ctx) {
  if (!list || !list.length) return '';
  const chipsHtml = list.map(x => `<button type="button" class="ma-xchip" data-extract="${escHtml(x.kind)}" aria-disabled="true" title="${escHtml(h.t('mail.app.read.extract_soon'))}">${icon(KIND_ICON[x.kind] || 'lightbulb')}<span>${escHtml(ctx.hidden ? MASK : x.title)}</span></button>`).join('');
  return `<section class="ma-extract" aria-label="${escHtml(h.t('mail.app.read.extract_title', { n: list.length }))}"><h3>${icon('auto_awesome')}<span>${escHtml(h.t('mail.app.read.extract_title', { n: list.length }))}</span></h3><div class="ma-xchips">${chipsHtml}</div><p class="ma-muted">${escHtml(h.t('mail.app.read.extract_note'))}</p></section>`;
}

function toolbarHtml(h, ctx) {
  const b = (act, ic, key, soon) => `<button type="button" class="ma-icon-btn" data-read-act="${escHtml(act)}" aria-label="${escHtml(h.t(key))}" title="${escHtml(h.t(key))}"${soon ? ' aria-disabled="true"' : ''}>${icon(ic)}</button>`;
  const doHtml = [['archive', 'folder', 'mail.app.act.archive'], ['trash', 'delete', 'mail.app.act.trash'], ['spam', 'flag', 'mail.app.act.spam'], ['move', 'folder_open', 'mail.app.act.move'], ['read', 'mark_chat_unread', 'mail.app.act.unread'], ['star', 'label', 'mail.app.act.star']].map(a => b(...a)).join('');
  const explainBtnHtml = ctx.caps && ctx.caps.explain ? b('explain', 'help', 'mail.app.read.explain') : '';
  const wr = !(ctx.caps && ctx.caps.compose);          // no mailbox can write, or this page cannot mount the card: the buttons say «coming soon»
  const soonHtml = [['reply', 'keyboard_return', 'mail.app.keys.reply', wr], ['reply_all', 'group', 'mail.app.keys.reply_all', wr], ['forward', 'arrow_forward', 'mail.app.keys.forward', wr], ['ask', 'auto_awesome', 'mail.app.read.ask', true]].map(a => b(...a)).join('');
  return `<div class="ma-read-tools" role="toolbar" aria-label="${escHtml(h.t('mail.app.read.tools'))}">${doHtml}<span class="ma-sep" aria-hidden="true"></span>${explainBtnHtml}${soonHtml}</div>`;
}

export function readingHtml(h, thread, ctx) {
  const msgs = thread.messages || [];
  const last = msgs.length - 1;
  const subject = ctx.hidden ? MASK : (cleanText(thread.subject) || h.t('mail.app.no_subject'));
  const msgsHtml = msgs.map((m, i) => messageHtml(h, { ...m, mailbox: m.mailbox || thread.mailbox }, i === last || ctx.open.has(m.id), { ...ctx, mailbox: thread.mailbox })).join('');
  const allOpen = msgs.every((m, i) => i === last || ctx.open.has(m.id));
  const toggleHtml = msgs.length > 1 ? `<button type="button" class="ma-btn ma-expand-all" data-act="thread-expand" aria-pressed="${String(allOpen)}">${icon(allOpen ? 'expand_less' : 'expand_more')}<span>${escHtml(h.t(allOpen ? 'mail.app.read.collapse_all' : 'mail.app.read.expand_all'))}</span></button>` : '';
  const truncHtml = thread.truncated ? `<p class="ma-banner" role="note">${icon('info')}<span>${escHtml(h.t('mail.app.thread_truncated'))}</span></p>` : '';
  return `<div class="ma-read-head"><button type="button" class="ma-icon-btn ma-back" data-act="back" aria-label="${escHtml(h.t('mail.app.back'))}">${icon('arrow_back')}</button><h2 id="ma-read-title">${escHtml(subject)}</h2>${msgs.length > 1 ? `<span class="ma-count-chip">${escHtml(h.t('mail.app.read.messages', { n: msgs.length }))}</span>` : ''}${toggleHtml}</div>` +
    toolbarHtml(h, ctx) + (ctx.explain ? explainHtml(h, ctx.explain, ctx) : '') + truncHtml + `<div class="ma-thread">${msgsHtml}</div>` + extractionsHtml(h, thread.extractions, ctx);
}

/** The popover of a link: the real host, why to be careful, and the choices. `info` is `linkInfo()`. */
export function linkPopHtml(h, info) {
  const notes = [info.otherSite ? 'other_site' : '', info.neverSeen ? 'never_seen' : '', info.punycode ? 'punycode' : ''].filter(Boolean);
  const notesHtml = notes.length ? `<ul class="ma-linknotes">${notes.map(n => `<li>${icon('warning')}<span>${escHtml(h.t(`mail.app.link.${n}`))}</span></li>`).join('')}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.link.fine'))}</p>`;
  const cleanedHtml = info.removed ? `<p class="ma-muted">${escHtml(h.t('mail.app.link.cleaned', { n: info.removed }))}</p>` : '';
  return `<div class="ma-modal-box ma-linkbox" role="dialog" aria-modal="true" aria-labelledby="ma-link-t" tabindex="-1">` +
    `<div class="ma-modal-head"><h2 id="ma-link-t">${escHtml(h.t('mail.app.link.title'))}</h2></div>` +
    `<p class="ma-linkhost">${escHtml(info.host)}</p><p class="ma-linkurl">${escHtml(info.url)}</p>${notesHtml}${cleanedHtml}` +
    `<div class="ma-linkbtns"><button type="button" class="ma-btn" data-link-do="open">${icon('open_in_new')}<span>${escHtml(h.t('mail.app.link.open'))}</span></button>` +
    `<button type="button" class="ma-btn" data-link-do="copy">${icon('content_copy')}<span>${escHtml(h.t('mail.app.link.copy'))}</span></button>` +
    `<button type="button" class="ma-btn ma-ghost" data-link-do="cancel">${escHtml(h.t('mail.app.link.cancel'))}</button></div></div>`;
}

export { hasQuoteNote };
