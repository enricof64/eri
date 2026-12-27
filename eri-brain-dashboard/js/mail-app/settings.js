// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), settings pages. Pure builders. Sections: accounts (sync mode live / index / full, backfill
 * progress, what ERI may do on each), rules and filters (the classic rules model: no rule can delete mail), labels, signatures
 * and vacation reply (coming soon: the server has no place for them yet), appearance (works today).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { SETTINGS } from './router.js';
import { chipHtml } from './list.js';
import { healthLineHtml } from './health.js';
import { messageHtml, skeletonHtml, errorHtml, soonHtml } from './states.js';
import { modeChoices, jobFacts, bigSize } from '../mail/copy-model.js';
import { badges } from '../mail/model.js';
import { canOrganise, organiseWhy } from '../mail/organise-model.js';
import { FIELDS, ACTIONS, TRIAGE, describe, previewFacts, canEnable, targetBadge } from '../mail/rules-model.js';
import { DENSITIES, SPLITS } from './prefs.js';
import { importPageHtml, blankState } from './import.js';
import { templatesPageHtml, blankTemplates } from './templates-ui.js';
import { sendPageHtml, blankSend } from './send-settings-ui.js';
import { attFacts, pathLabel } from '../mail/filing-model.js';
import { microsoftBlockHtml } from './microsoft-connect.js';

const MASK = '••••••';
const MODE_RANK = { live: 0, index: 1, full: 2 };

export function settingsNavHtml(h, section, importOn = false, templatesOn = false) {
  // «Import from a file» is off by default on the server: its entry shows only when the server says it is on (or you are on its page)
  const itemsHtml = SETTINGS.filter(s => (s !== 'import' || importOn || s === section) && (s !== 'templates' || templatesOn || s === section)).map(s => `<li><a class="ma-nav-link" href="${escHtml(h.href('settings', s))}"${s === section ? ' aria-current="page"' : ''}><span>${escHtml(h.t(`mail.app.set.nav.${s}`))}</span></a></li>`).join('');
  return `<nav class="ma-setnav" aria-label="${escHtml(h.t('mail.app.set.title'))}"><ul class="ma-nav">${itemsHtml}</ul></nav>`;
}

function progressHtml(h, f) {
  const known = ['queued', 'running', 'throttled', 'paused', 'canceling', 'done', 'done_with_gaps', 'failed', 'canceled'];
  const words = h.t(`mail.app.set.job.${known.includes(f.state) ? f.state : 'other'}`);
  return `<div class="ma-progress"><progress class="ma-prog" max="100" value="${Number(f.pct)}" aria-label="${escHtml(h.t('mail.app.set.backfill'))}">${Number(f.pct)}%</progress>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.set.backfill_line', { done: f.handled, total: f.total, pct: f.pct, state: words }))}</p></div>`;
}

/** An archive imported from a file: read only, no provider, no mode, nothing to reconnect. Says so, shows what it holds, offers to delete it. */
function fileCardHtml(h, a, ctx) {
  const name = ctx.hidden ? MASK : a.label;
  const usageHtml = a.usedBytes ? `<span class="ma-muted">${escHtml(h.t('mail.app.set.used', { size: bigSize(a.usedBytes) }))}</span>` : '';
  const chipFileHtml = chipHtml(h, a);
  return `<article class="ma-card ma-acc ma-acc-file" data-account-card="${escHtml(a.id)}"><header>${chipFileHtml}<div><h3>${escHtml(name)}</h3><p class="ma-muted">${escHtml(h.t('mail.app.set.kind.file'))}</p></div>` +
    `<span class="ma-tag">${escHtml(h.t('mail.app.set.depth.connect'))}</span></header><p class="ma-muted">${escHtml(h.t('mail.app.set.file_note'))}</p>` +
    `<div class="ma-card-btns"><button type="button" class="ma-btn ma-ghost" data-file-delete="${escHtml(a.id)}">${escHtml(h.t('mail.app.set.file_delete'))}</button>${usageHtml}</div></article>`;
}

export function accountCardHtml(h, a, ctx) {
  if (a.kind === 'file') return fileCardHtml(h, a, ctx);
  const b = badges(a);
  const reauth = a.state && a.state !== 'ok';
  const name = ctx.hidden ? MASK : a.label;
  const addr = ctx.hidden ? '' : (a.address || '');
  const job = ctx.jobs[a.id] ? jobFacts(ctx.jobs[a.id]) : (a.backfill ? { state: a.backfill.paused ? 'paused' : (a.backfill.done >= a.backfill.total ? 'done' : 'running'), pct: a.backfill.total ? Math.floor((a.backfill.done / a.backfill.total) * 100) : 0, handled: a.backfill.done, total: a.backfill.total, canPause: false, canResume: false, id: '' } : null);
  const choices = modeChoices({ mode: a.mode, copy_modes: a.copy_modes || (a.owner_kind === 'agent' ? ['live'] : ['live', 'index', 'full']) });
  const modesHtml = choices.map(c => {
    const down = MODE_RANK[c.id] < MODE_RANK[a.mode];
    const ok = c.enabled && !down && a.owner_kind !== 'agent';
    return `<label class="ma-mode${c.current ? ' ma-mode-on' : ''}${ok || c.current ? '' : ' ma-mode-off'}"><input type="radio" name="mode-${escHtml(a.id)}" value="${escHtml(c.id)}" data-mode="${escHtml(a.id)}"${c.current ? ' checked' : ''}${ok || c.current ? '' : ' disabled'}>` +
      `<span><b>${escHtml(h.t(`mail.app.mode.${c.id}`))}</b><small>${escHtml(h.t(`mail.app.set.mode_${c.id}`))}</small></span></label>`;
  }).join('');
  const downNoteHtml = choices.some(c => MODE_RANK[c.id] < MODE_RANK[a.mode]) ? `<p class="ma-muted">${escHtml(h.t('mail.app.set.mode_down'))} <a href="${escHtml(h.href('legacy'))}">${escHtml(h.t('mail.app.open_legacy'))}</a></p>` : '';
  const jobHtml = job ? progressHtml(h, job) : '';
  const btnsHtml = job && job.id ? `${job.canPause ? `<button type="button" class="ma-btn" data-job="pause" data-mailbox="${escHtml(a.id)}" data-jid="${escHtml(job.id)}">${escHtml(h.t('mail.app.set.pause'))}</button>` : ''}${job.canResume ? `<button type="button" class="ma-btn" data-job="resume" data-mailbox="${escHtml(a.id)}" data-jid="${escHtml(job.id)}">${escHtml(h.t('mail.app.set.resume'))}</button>` : ''}` : '';
  const why = organiseWhy(a);
  const permsHtml = [
    ['organise', canOrganise(a) ? 'on' : 'off', canOrganise(a) ? h.t('mail.app.set.perm_on') : h.t(`mail.app.off.${why || 'off'}`)],
    ['send', 'off', h.t('mail.app.set.perm_send_soon')],
    ['ai_cloud', 'off', h.t('mail.app.set.perm_ai_off')],
  ].map(([k, s, note]) => `<li class="ma-perm ma-perm-${escHtml(s)}">${icon(s === 'on' ? 'check_circle' : 'block')}<span><b>${escHtml(h.t(`mail.app.set.perm.${k}`))}</b><small>${escHtml(note)}</small></span></li>`).join('');
  const stateHtml = reauth ? `<p class="ma-banner" role="status">${icon('warning')}<span>${escHtml(h.t('mail.app.err.reauth.body'))}</span><a class="ma-btn" href="./">${escHtml(h.t('mail.app.set.reconnect'))}</a></p>` : '';
  const healthHtml = reauth ? '' : healthLineHtml(h, a, { hidden: ctx.hidden });          // a reauth state already has its own reconnect banner
  const usageHtml = a.usedBytes ? `<span class="ma-muted">${escHtml(h.t('mail.app.set.used', { size: bigSize(a.usedBytes) }))}</span>` : '';
  const audKey = ['only_you', 'chat_read', 'chat_read_write'].includes(b.audience) ? b.audience : 'only_you';
  const audHtml = a.audience ? `<span class="ma-tag" title="${escHtml(h.t('mail.app.set.aud_hint'))}">${escHtml(h.t(`mail.app.set.aud.${audKey}`) + (b.agents ? ' ' + h.t('mail.app.set.aud.plus_agents', { n: b.agents }) : ''))}</span>` : '';
  const noteKey = String(a.mode_note || '').replace(/^mail\./, '');
  const noteTxtHtml = ['store_unavailable', 'store_key_missing', 'store_key_invalid', 'full_later'].includes(noteKey) ? `<p class="ma-muted">${escHtml(h.t(`mail.app.set.mode_note.${noteKey}`))}</p>` : '';
  const liveHtml = a.mode === 'live' && !reauth && a.owner_kind !== 'agent' ? `<p class="ma-muted">${escHtml(h.t('mail.app.set.live_note'))}</p>` : '';
  const chipAccHtml = chipHtml(h, a);
  return `<article class="ma-card ma-acc" data-account-card="${escHtml(a.id)}"><header>${chipAccHtml}<div><h3>${escHtml(name)}</h3><p class="ma-muted">${escHtml(addr)} · ${escHtml(h.t(`mail.app.set.kind.${a.kind === 'gmail' || a.kind === 'microsoft' || a.kind === 'shared' ? a.kind : 'imap'}`))}</p></div>` +
    `<span class="ma-tag">${escHtml(h.t(`mail.app.set.depth.${b.depth === 'organize' ? 'organize' : 'connect'}`))}</span>${b.agent ? `<span class="ma-tag">${escHtml(h.t('mail.app.set.agent'))}</span>` : ''}</header>${audHtml}${stateHtml}${healthHtml}${noteTxtHtml}${liveHtml}` +
    `<fieldset class="ma-modes"><legend>${escHtml(h.t('mail.app.set.sync_mode'))}</legend>${modesHtml}</fieldset>${downNoteHtml}${jobHtml}<div class="ma-card-btns">${btnsHtml}${usageHtml}</div>` +
    `<ul class="ma-perms" aria-label="${escHtml(h.t('mail.app.set.perms'))}">${permsHtml}</ul></article>`;
}

export function accountsPageHtml(h, accounts, ctx) {
  const cardsHtml = accounts.map(a => accountCardHtml(h, a, ctx)).join('');
  const msHtml = microsoftBlockHtml(h, ctx && ctx.ms);
  return `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.accounts'))}</h2><a class="ma-btn" href="./">${icon('person_add')}<span>${escHtml(h.t('mail.app.set.add_account'))}</span></a></div>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.set.accounts_intro'))}</p>${cardsHtml}${msHtml}` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.set.copy_tools'))} <a href="${escHtml(h.href('legacy'))}">${escHtml(h.t('mail.app.open_legacy'))}</a></p>`;
}

// ── rules ────────────────────────────────────────────────────────────────────────────────────────────────
function ruleLineHtml(h, r, ctx) {
  const d = describe(r);
  const conds = d.conditions.map(c => `${h.t(`mail.app.rule.field.${c.field}`)} ${h.t(`mail.app.rule.op.${c.op}`)} ${ctx.hidden ? MASK : String(c.value)}`).join(` ${h.t(`mail.app.rule.join.${d.join}`)} `);
  const acts = d.actions.map(a => h.t(`mail.app.rule.action.${a.action}`) + (a.target ? ` ${ctx.hidden ? MASK : a.target}` : '')).join(', ');
  return `${h.t('mail.app.rule.if')} ${conds} ${h.t('mail.app.rule.then')} ${acts}${d.stop ? ` · ${h.t('mail.app.rule.stop')}` : ''}`;
}

function previewHtml(h, p) {
  const f = previewFacts(p);
  if (!f) return '';
  const by = f.by.map(x => `${h.t(`mail.app.rule.action.${x.action}`)}: ${Number(x.n)}`).join(', ');
  return `<p class="ma-preview" role="status">${escHtml(h.t('mail.app.rule.preview_line', { touch: f.touch, checked: f.checked }))}${by ? ` (${escHtml(by)})` : ''}</p>`;
}

export function ruleRowHtml(h, r, ctx) {
  const enableOffHtml = canEnable(r) ? '' : ' aria-disabled="true"';
  const toggleHtml = r.enabled
    ? `<button type="button" class="ma-btn" data-rule="disable" data-rid="${escHtml(r.id)}">${escHtml(h.t('mail.app.rule.disable'))}</button>`
    : `<button type="button" class="ma-btn" data-rule="enable" data-rid="${escHtml(r.id)}"${enableOffHtml} title="${escHtml(canEnable(r) ? '' : h.t('mail.app.rule.preview_first'))}">${escHtml(h.t('mail.app.rule.enable'))}</button>`;
  const line = ruleLineHtml(h, r, ctx);
  const pvHtml = ctx.previews[r.id] ? previewHtml(h, ctx.previews[r.id]) : '';
  const name = ctx.hidden ? MASK : r.name;
  return `<li class="ma-rule${r.enabled ? ' ma-rule-on' : ''}" data-rule-id="${escHtml(r.id)}"><div class="ma-rule-main"><b>${escHtml(name)}</b> <span class="ma-tag">${escHtml(h.t(`mail.app.rule.target.${targetBadge(r)}`))}</span> <span class="ma-tag">${escHtml(h.t(r.enabled ? 'mail.app.rule.on' : 'mail.app.rule.off'))}</span><p class="ma-muted">${escHtml(line)}</p>${pvHtml}</div>` +
    `<div class="ma-rule-btns"><button type="button" class="ma-btn" data-rule="preview" data-rid="${escHtml(r.id)}">${escHtml(h.t('mail.app.rule.preview'))}</button>${toggleHtml}<button type="button" class="ma-btn" data-rule="edit" data-rid="${escHtml(r.id)}">${escHtml(h.t('mail.app.rule.edit'))}</button><button type="button" class="ma-btn ma-ghost" data-rule="delete" data-rid="${escHtml(r.id)}">${escHtml(h.t('mail.app.rule.delete'))}</button></div></li>`;
}

const sel = (name, idx, opts, cur, labelOf) => `<select data-f="${escHtml(name)}" data-i="${Number(idx)}">${opts.map(o => `<option value="${escHtml(o)}"${o === cur ? ' selected' : ''}>${escHtml(labelOf(o))}</option>`).join('')}</select>`;

export function ruleFormHtml(h, f) {
  const condRowsHtml = f.conditions.map((c, i) => {
    const meta = FIELDS[c.field] || FIELDS.subject;
    const fieldHtml = sel('cfield', i, Object.keys(FIELDS), c.field, k => h.t(`mail.app.rule.field.${k}`));
    const opHtml = sel('cop', i, meta.ops, meta.ops.includes(c.op) ? c.op : meta.ops[0], k => h.t(`mail.app.rule.op.${k}`));
    const valueHtml = meta.type === 'triage' ? sel('cvalue', i, TRIAGE, c.value, k => h.t(`mail.app.triage.${k}`)) : meta.type === 'bool' ? sel('cvalue', i, ['true', 'false'], String(c.value), k => h.t(`mail.app.rule.bool.${k}`)) : `<input type="${meta.type === 'number' ? 'number' : 'text'}" data-f="cvalue" data-i="${Number(i)}" value="${escHtml(c.value)}" aria-label="${escHtml(h.t('mail.app.rule.value'))}">`;
    return `<div class="ma-cond">${fieldHtml}${opHtml}${valueHtml}<button type="button" class="ma-icon-btn" data-rule="cond-del" data-i="${Number(i)}" aria-label="${escHtml(h.t('mail.app.rule.remove_condition'))}">${icon('close')}</button></div>`;
  }).join('');
  const actRowsHtml = f.then.map((a, i) => {
    const needsTarget = (ACTIONS.find(x => x.id === a.action) || {}).needs;
    const actHtml = sel('aaction', i, ACTIONS.map(x => x.id), a.action, k => h.t(`mail.app.rule.action.${k}`));
    const targetHtml = needsTarget ? `<input type="${needsTarget === 'days' ? 'number' : 'text'}" data-f="atarget" data-i="${Number(i)}" value="${escHtml(a.target)}" aria-label="${escHtml(h.t('mail.app.rule.target_value'))}">` : '';
    return `<div class="ma-cond">${actHtml}${targetHtml}<button type="button" class="ma-icon-btn" data-rule="act-del" data-i="${Number(i)}" aria-label="${escHtml(h.t('mail.app.rule.remove_action'))}">${icon('close')}</button></div>`;
  }).join('');
  return `<form class="ma-card ma-ruleform" data-rule-form><h3>${escHtml(h.t(f.id ? 'mail.app.rule.edit_title' : 'mail.app.rule.new_title'))}</h3>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.rule.name'))}</span><input type="text" data-f="name" value="${escHtml(f.name)}" required></label>` +
    `<fieldset><legend>${escHtml(h.t('mail.app.rule.if'))} ${sel('join', 0, ['all', 'any'], f.join, k => h.t(`mail.app.rule.join_label.${k}`))}</legend>${condRowsHtml}<button type="button" class="ma-btn" data-rule="cond-add">${icon('add')}<span>${escHtml(h.t('mail.app.rule.add_condition'))}</span></button></fieldset>` +
    `<fieldset><legend>${escHtml(h.t('mail.app.rule.then'))}</legend>${actRowsHtml}<button type="button" class="ma-btn" data-rule="act-add">${icon('add')}<span>${escHtml(h.t('mail.app.rule.add_action'))}</span></button></fieldset>` +
    `<label class="ma-switch"><input type="checkbox" data-f="stop"${f.stop ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.rule.stop_label'))}</span></label>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.rule.no_delete'))}</p>` +
    `<div class="ma-card-btns"><button type="submit" class="ma-btn ma-primary">${escHtml(h.t('mail.app.rule.save'))}</button><button type="button" class="ma-btn ma-ghost" data-rule="cancel">${escHtml(h.t('mail.app.cancel'))}</button></div></form>`;
}

export function rulesPageHtml(h, st) {
  const boxes = st.accounts.filter(a => a.owner_kind !== 'agent');
  const pickHtml = `<label class="ma-field"><span>${escHtml(h.t('mail.app.rule.account'))}</span><select data-rules-account>${boxes.map(a => `<option value="${escHtml(a.id)}"${a.id === st.mailbox ? ' selected' : ''}>${escHtml(st.hidden ? MASK : a.label)}</option>`).join('')}</select></label>`;
  let bodyHtml;
  if (st.error) bodyHtml = errorHtml(h, st.error);
  else if (st.loading) bodyHtml = skeletonHtml(h, 3);
  else if (!st.supported) bodyHtml = messageHtml(h, { kind: 'soon', title: h.t('mail.app.set.rules_off_title'), body: h.t('mail.app.set.rules_off_body'), action: { href: h.href('legacy'), label: h.t('mail.app.open_legacy') } });
  else {
    const listHtml = st.rules.map(r => ruleRowHtml(h, r, st)).join('');
    bodyHtml = (st.rules.length ? `<ul class="ma-rules-list">${listHtml}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.rule.none'))}</p>`) + (st.form ? ruleFormHtml(h, st.form) : `<button type="button" class="ma-btn ma-primary" data-rule="new">${icon('add')}<span>${escHtml(h.t('mail.app.rule.new'))}</span></button>`);
  }
  return `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.rules'))}</h2></div><p class="ma-muted">${escHtml(h.t('mail.app.rule.intro'))}</p>${pickHtml}${bodyHtml}`;
}


// ── attachments: the text of attachments in the search index, and filing into ERI Files ───────────────────
function attBoxHtml(h, a, s, hidden) {
  const f = attFacts(s);
  const name = hidden ? MASK : a.label;
  const stateTxt = h.t(`mail.app.att.state.${f.state}`) + (f.reason ? ` (${h.t(`mail.app.att.reason.${f.reason}`)})` : '');
  const countsHtml = f.enabled ? `<p class="ma-muted">${escHtml(h.t('mail.app.att.counts', { indexed: f.indexed, pending: f.pending, skipped: f.skipped, failed: f.failed }))}</p>` : '';
  const whyHtml = f.reasons.length ? `<ul class="ma-muted">${f.reasons.map(r => `<li>${escHtml(h.t('mail.app.att.why', { reason: h.t(`mail.app.att.reason.${r.code}`), n: r.n }))}</li>`).join('')}</ul>` : '';
  const swHtml = `<label class="ma-switch"><input type="checkbox" data-att-switch="${escHtml(a.id)}"${f.enabled ? ' checked' : ''}${f.canSwitch ? '' : ' disabled'}> <span>${escHtml(h.t('mail.app.set.on'))}</span></label>`;
  const existingHtml = f.enabled || !f.canSwitch ? '' : `<label class="ma-switch"><input type="checkbox" data-att-existing="${escHtml(a.id)}"> <span>${escHtml(h.t('mail.app.att.existing'))}</span></label>`;
  const runHtml = f.canRun ? `<button type="button" class="ma-btn" data-att="run" data-mailbox="${escHtml(a.id)}">${escHtml(h.t('mail.app.att.run'))}</button>` : '';
  const retryHtml = f.canRetry ? `<button type="button" class="ma-btn" data-att="retry" data-mailbox="${escHtml(a.id)}">${escHtml(h.t('mail.app.att.retry'))}</button>` : '';
  const offHtml = f.canSwitch ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.att.operator_off'))}</p>`;
  return `<article class="ma-card" data-att-card="${escHtml(a.id)}"><h3>${escHtml(name)}</h3><p role="status"><b>${escHtml(stateTxt)}</b></p>${countsHtml}${whyHtml}${offHtml}<div class="ma-card-btns">${swHtml}${existingHtml}${runHtml}${retryHtml}</div></article>`;
}

function filingSettingsHtml(h, f) {
  if (f.loading) return skeletonHtml(h, 3);
  if (!f.supported) return `<p class="ma-muted">${escHtml(h.t('mail.app.file.set.off'))}</p>`;
  if (f.error) return errorHtml(h, f.error);
  const rules = (f.rules || []).map(r => `<li class="ma-rule-row"><span>${escHtml(h.t('mail.app.file.set.rule', { domain: r.domain, ext: r.ext, path: r.path ? r.path.join(' / ') : h.t('mail.app.file.set.stale'), n: Number(r.count) }))}</span>` +
    `<button type="button" class="ma-btn ma-ghost" data-filing-rule-del="${escHtml(r.id)}">${escHtml(h.t('mail.app.file.set.forget'))}</button></li>`).join('');
  const folders = (f.tree || []).map(t => `<li class="ma-hint-row" data-hint-row="${escHtml(t.id)}"><span class="ma-hint-path">${escHtml(pathLabel(t))}</span>` +
    `<input type="text" maxlength="200" data-hint="${escHtml(t.id)}" value="${escHtml((t.hint && t.hint.text) || '')}" placeholder="${escHtml(h.t('mail.app.file.set.hint_ph'))}" aria-label="${escHtml(h.t('mail.app.file.set.hint', { path: pathLabel(t) }))}">` +
    `<label class="ma-switch"><input type="checkbox" data-hint-off="${escHtml(t.id)}"${t.hint && t.hint.off ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.file.set.never'))}</span></label>` +
    `<label class="ma-switch"><input type="checkbox" data-hint-sens="${escHtml(t.id)}"${t.hint && t.hint.sensitive_ok ? ' checked' : ''}${t.own ? ' disabled' : ''}> <span>${escHtml(h.t('mail.app.file.set.sensitive_ok'))}</span></label></li>`).join('');
  return `<h3>${escHtml(h.t('mail.app.file.set.rules'))}</h3>${rules ? `<ul class="ma-rules-list">${rules}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.file.set.no_rules'))}</p>`}` +
    `<h3>${escHtml(h.t('mail.app.file.set.folders'))}</h3><p class="ma-muted">${escHtml(h.t('mail.app.file.set.folders_note'))}</p>${folders ? `<ul class="ma-rules-list">${folders}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.file.set.no_folders'))}</p>`}` +
    `<button type="button" class="ma-btn" data-filing-refresh>${escHtml(h.t('mail.app.file.set.refresh'))}</button>`;
}

export function attachmentsPageHtml(h, att, st = {}) {
  const boxes = (st.accounts || []).filter(a => a.owner_kind !== 'agent' && a.mode !== 'live');
  const cards = boxes.map(a => attBoxHtml(h, a, (att.boxes || {})[a.id], !!st.hidden)).join('');
  const textHtml = att.loading ? skeletonHtml(h, 3) : (cards || `<p class="ma-muted">${escHtml(h.t('mail.app.att.no_boxes'))}</p>`);
  const filingHtml = filingSettingsHtml(h, att.filing || { loading: false, supported: false });
  return `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.attachments'))}</h2></div><h3>${escHtml(h.t('mail.app.att.title'))}</h3><p class="ma-muted">${escHtml(h.t('mail.app.att.intro'))}</p>${textHtml}` +
    `<h2 class="ma-set-sub">${escHtml(h.t('mail.app.file.set.title'))}</h2><p class="ma-muted">${escHtml(h.t('mail.app.file.set.intro'))}</p>${filingHtml}`;
}

// ── appearance ───────────────────────────────────────────────────────────────────────────────────────────
export function appearancePageHtml(h, prefs, themeChoice) {
  const seg = (name, vals, cur) => `<div class="ma-seg" role="group" aria-label="${escHtml(h.t(`mail.app.${name}.label`))}">${vals.map(v => `<button type="button" data-pref="${name}" data-value="${v}" aria-pressed="${String(cur === v)}">${escHtml(h.t(`mail.app.${name}.${v}`))}</button>`).join('')}</div>`;
  const row = (label, note, ctlHtml) => `<div class="ma-setrow"><div><b>${escHtml(label)}</b><p class="ma-muted">${escHtml(note)}</p></div>${ctlHtml}</div>`;
  const themeBtn = `<div class="ma-seg" role="group" aria-label="${escHtml(h.t('mail.app.set.theme'))}">${['auto', 'light', 'dark'].map(v => `<button type="button" data-theme-set="${v}" aria-pressed="${String(themeChoice === v)}">${escHtml(h.t(`mail.app.theme_mode.${v}`))}</button>`).join('')}</div>`;
  const sw = (pref, on) => `<label class="ma-switch"><input type="checkbox" data-pref-switch="${escHtml(pref)}"${on ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.set.on'))}</span></label>`;
  return `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.appearance'))}</h2></div>` +
    row(h.t('mail.app.density.label'), h.t('mail.app.set.density_note'), seg('density', DENSITIES, prefs.density)) +
    row(h.t('mail.app.split.label'), h.t('mail.app.set.split_note'), seg('split', SPLITS, prefs.split)) +
    row(h.t('mail.app.set.theme'), h.t('mail.app.set.theme_note'), themeBtn) +
    row(h.t('mail.app.keys.enable'), h.t('mail.app.set.keys_note'), sw('keys', prefs.keys)) +
    row(h.t('mail.app.hide'), h.t('mail.app.set.hide_note'), sw('hidden', prefs.hidden)) +
    `<p class="ma-muted">${escHtml(h.t('mail.app.set.prefs_where'))}</p>`;
}

export function settingsPageHtml(h, st) {
  let contentHtml;
  if (st.section === 'accounts') contentHtml = st.loading ? skeletonHtml(h, 4) : (st.error ? errorHtml(h, st.error) : accountsPageHtml(h, st.accounts, st));
  else if (st.section === 'rules') contentHtml = rulesPageHtml(h, st.rules);
  else if (st.section === 'attachments') contentHtml = attachmentsPageHtml(h, st.att || {}, st);
  else if (st.section === 'appearance') contentHtml = appearancePageHtml(h, st.prefs, st.themeChoice);
  else if (st.section === 'import') contentHtml = importPageHtml(h, st.import || blankState());
  else if (st.section === 'templates') contentHtml = templatesPageHtml(h, st.templates || blankTemplates());
  else if (st.section === 'signatures') contentHtml = st.loading ? skeletonHtml(h, 3) : sendPageHtml(h, st.accounts, st.send || blankSend(), { hidden: !!st.hidden });
  else contentHtml = `<div class="ma-set-head"><h2>${escHtml(h.t(`mail.app.set.nav.${st.section}`))}</h2></div>${soonHtml(h, st.section === 'labels' ? 'labels' : st.section)}`;
  const navHtml = settingsNavHtml(h, st.section, !!(st.import && st.import.enabled), !!(st.templates && st.templates.enabled));
  return `<div class="ma-settings">${navHtml}<div class="ma-set-body">${contentHtml}</div></div>`;
}
