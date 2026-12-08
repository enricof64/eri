// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Skills — the «Skill» tab of the Agent Studio (docs/brain-assist/SPEC.md
 * §41). Each person sees ERI's built-in skills, the installation's and their
 * own; turns each on or off and picks its mode («sempre attiva» / «su
 * richiesta» / «catalogo»: not in the prompt, ERI finds it when asked by
 * name, §42.8); writes their own, imports one from a URL or a whole
 * repository / hub index as a catalog (each skill reviewed before it is
 * added; updates are manual); searches and switches whole collections;
 * administrators add install-wide skills and decide which start on for
 * everyone. Skills are text only. Each skill also has a scope (SPEC §53:
 * Personal, work spaces or everywhere), and the person picks the scope of
 * the skills they create from now on. And a target (§42.11): ERI's chat,
 * ERI Code or both; the list can show only the skills of one side. SPEC §159:
 * the procedures ERI learned have their own section (why, use, «nuova», to
 * look at again, «Annulla» of ERI's last change, the switch that lets ERI
 * learn), every skill of mine its versions with «Ripristina», and «Esporta»
 * downloads my skills as SKILL.md files in a zip.
 *
 * Mounted inside studio-ui.js (it owns the root and the listeners and calls
 * the handlers here). Every server string is escaped. Pure part: skills.js.
 */
import { t, lang } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as SK from './skills.js';

const enc = encodeURIComponent;
const K = { data: null, page: 'list', cur: null, busy: false, imp: null, upd: null, q: '', col: null, side: '', vers: null, file: null };
let redraw = () => {};
// The Studio's transport: the chat's, so a work conversation's space goes along (SPEC §131).
let transport = rawAssist;
const assist = (path, opts) => transport(path, opts);
let errorText = e => String((e && e.message) || e);

const badge = (text, tone) => `<span class="chat-auto-badge" data-tone="${escHtml(tone || 'idle')}">${escHtml(text)}</span>`;
const fail = e => toast(errorText(e));

/** `c`: {render(), errorText(e)} from the Studio. */
export function configure(c) {
  if (c.render) redraw = c.render;
  if (c.assist) transport = c.assist;
  if (c.errorText) errorText = c.errorText;
}

export function reset() { K.page = 'list'; K.cur = null; K.imp = null; K.upd = null; K.col = null; K.vers = null; K.file = null; }

export async function load() {
  try { K.data = await assist('/v1/skills'); } catch (e) { fail(e); K.data = K.data || { skills: [], can_manage: false }; }
  redraw();
}

const admin = () => !!(K.data && K.data.can_manage);

// ── rendering ───────────────────────────────────────────────────────────────

export function html() {
  if (!K.data) { load(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (K.page === 'form') return formHtml();
  if (K.page === 'import') return importHtml();
  if (K.page === 'collection') return collectionHtml();
  if (K.page === 'view' && K.cur) return viewHtml(K.cur);
  const g = SK.skillGroups(K.data.skills);
  const n = (K.data.skills || []).length;
  let out = `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.lead'))}</p>
` + scopeDefaultHtml() + sideHtml() + `
    <div class="chat-auto-row">
      <input type="search" class="st-sk-search" data-sk-i="search" maxlength="80" value="${escHtml(K.q)}"
        placeholder="${escHtml(t('tab.chat.studio.sk.search', { n }))}" aria-label="${escHtml(t('tab.chat.studio.sk.search', { n }))}">
      <span class="chat-grow"></span>
      <button type="button" class="btn" data-sk="import">${escHtml(t('tab.chat.studio.sk.imp.open'))}</button>
      <button type="button" class="btn" data-sk="collection">${escHtml(t('tab.chat.studio.sk.col.open'))}</button>
      <button type="button" class="btn" data-sk="export" data-which="mine">${escHtml(t('tab.chat.studio.sk.learn.export_mine'))}</button>
      <button type="button" class="btn btn--primary" data-sk="new">＋ ${escHtml(t('tab.chat.studio.sk.new'))}</button></div>`;
  for (const o of SK.ORIGINS) {
    if (o !== 'personal' && !g[o].length) continue;
    if (o === 'personal') { out += personalHtml(g[o]); continue; }
    out += `<section class="chat-gal-sec"><h3>${escHtml(t(`tab.chat.studio.sk.origin.${o}`))}</h3>`
      + '<ul class="st-agents">' + g[o].map(card).join('') + '</ul></section>';
  }
  return out;
}

/** §42.11: show all skills, or only those of ERI's chat / of ERI Code. */
function sideHtml() {
  const opts = [['', t('tab.chat.studio.sk.target.all')], ['chat', t('tab.chat.studio.sk.target.chat')],
    ['code', t('tab.chat.studio.sk.target.code')]]
    .map(([v, l]) => `<option value="${escHtml(v)}"${K.side === v ? ' selected' : ''}>${escHtml(l)}</option>`).join('');
  return `<div class="chat-auto-row"><label class="chat-check">${escHtml(t('tab.chat.studio.sk.target.show'))}
      <select data-sk-c="side">` + opts + `</select></label></div>`;
}

const targetOptions = cur => SK.TARGETS.map(tg => `<option value="${escHtml(tg)}"${cur === tg ? ' selected' : ''}>${escHtml(t(`tab.chat.studio.sk.target.${tg}`))}</option>`).join('');

/** SPEC §53: the scope new skills of mine get (setting `skills_default_scope`). */
function scopeDefaultHtml() {
  const cur = (K.data && K.data.default_scope) || 'personal';
  const opts = SK.SCOPES.map(sc => `<option value="${escHtml(sc)}"${cur === sc ? ' selected' : ''}>${escHtml(t(`tab.chat.studio.sk.scope.${sc}`))}</option>`).join('');
  return `<div class="chat-auto-row"><label class="chat-check">${escHtml(t('tab.chat.studio.sk.scope.default_label'))}
      <select data-sk-c="default-scope">` + opts + `</select></label>
    <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.scope.hint'))}</small></div>`;
}

/** SPEC §159: the procedures ERI learned, with the switch that lets it learn. */
function learnedHtml(list) {
  const L = (K.data && K.data.learning) || { enabled: true };
  return `<section class="chat-gal-sec st-sk-learned"><h3>${escHtml(t('tab.chat.studio.sk.learn.title'))}</h3>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.learn.lead'))}</p>
    <div class="chat-auto-row"><label class="chat-check"><input type="checkbox" data-sk-c="learn"${L.enabled ? ' checked' : ''}>
      ${escHtml(t('tab.chat.studio.sk.learn.toggle'))}</label><span class="chat-grow"></span>
      <button type="button" class="btn" data-sk="export" data-which="learned"${list.length ? '' : ' disabled'}>${escHtml(t('tab.chat.studio.sk.learn.export_learned'))}</button></div>`
    + (list.length ? '<ul class="st-agents">' + list.map(card).join('') + '</ul>'
      : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.sk.learn.empty'))}</p>`) + '</section>';
}

/** SPEC §852: the switch that lets ERI search the Hub and offer an item (it installs nothing by itself). */
function hubSuggestHtml() {
  const H = (K.data && K.data.hub_discovery) || { enabled: true };
  return `<section class="chat-gal-sec st-sk-hub"><h3>${escHtml(t('tab.chat.studio.sk.hub.title'))}</h3>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.hub.lead'))}</p>
    <div class="chat-auto-row"><label class="chat-check"><input type="checkbox" data-sk-c="hub-suggest"${H.enabled ? ' checked' : ''}>
      ${escHtml(t('tab.chat.studio.sk.hub.toggle'))}</label></div></section>`;
}

/** My skills: what ERI learned, the loose ones, then one section per imported collection. */
function personalHtml(all) {
  const { learned, others: list } = SK.splitLearned(all);
  const { loose, collections } = SK.byCollection(list);
  let out = learnedHtml(learned) + hubSuggestHtml() + `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.origin.personal'))}</h3>`
    + (loose.length ? '<ul class="st-agents">' + loose.map(card).join('') + '</ul>'
      : (collections.length ? '' : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.sk.mine_empty'))}</p>`))
    + '</section>';
  for (const c of collections) {
    out += `<section class="chat-gal-sec st-sk-col"><h3>${escHtml(t('tab.chat.studio.sk.col.section', { name: c.name }))}</h3>
      <div class="chat-auto-row"><span class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.col.count', { on: c.on, n: c.skills.length }))}</span>
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-sk="col-on" data-col="${escHtml(c.name)}"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.col.all_on'))}</button>
        <button type="button" class="btn" data-sk="col-off" data-col="${escHtml(c.name)}"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.col.all_off'))}</button>
        <button type="button" class="btn" data-sk="col-delete" data-col="${escHtml(c.name)}"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.col.delete'))}</button></div>
      <ul class="st-agents">` + c.skills.map(card).join('') + '</ul></section>';
  }
  return out;
}

function card(s) {
  const ps = SK.promptState(s);
  const modes = SK.MODES.map(m => `<option value="${escHtml(m)}"${s.mode === m ? ' selected' : ''}${m === 'always' && !SK.fitsAlways(s, K.data.limits) ? ' disabled' : ''}>${escHtml(t(`tab.chat.studio.sk.mode.${m}`))}</option>`).join('');
  const acts = [`<button type="button" class="btn" data-sk="view" data-id="${escHtml(s.id)}">${escHtml(t(s.editable ? 'tab.chat.gallery.act_edit' : 'tab.chat.studio.sk.read'))}</button>`];
  if (s.custom) acts.push(`<button type="button" class="btn" data-sk="reset" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.studio.sk.reset'))}</button>`);
  if (s.learned && s.learned.undo && s.editable) acts.push(`<button type="button" class="btn" data-sk="undo" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.studio.sk.learn.undo'))}</button>`);
  if (s.editable) acts.push(`<button type="button" class="btn" data-sk="delete" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.studio.sk.delete'))}</button>`);
  const use = s.learned ? SK.usageLine(s, d => new Date(d).toLocaleDateString(lang)) : null;
  const def = s.can_set_default ? `<label class="chat-check"><input type="checkbox" data-sk-c="default" data-id="${escHtml(s.id)}"${s.default_on ? ' checked' : ''}>
      ${escHtml(t('tab.chat.studio.sk.default_on'))}</label>` : '';
  const curScope = s.scope || 'everywhere';
  const scopes = SK.SCOPES.map(sc => `<option value="${escHtml(sc)}"${curScope === sc ? ' selected' : ''}>${escHtml(t(`tab.chat.studio.sk.scope.${sc}`))}</option>`).join('');
  const off = !SK.reaches(s, K.side);
  const hidden = !SK.matches(s, K.q) || off;
  return `<li class="chat-auto-item st-skill" data-q="${escHtml(SK.searchText(s))}"${off ? ' data-side="off"' : ''}${hidden ? ' hidden' : ''}>
    <div class="chat-auto-row"><strong>${escHtml(s.name)}</strong>`
    + badge(t(`tab.chat.studio.sk.state.${ps.key}`), ps.tone)
    + (s.source && s.source.licence ? badge(t('tab.chat.studio.sk.licence', { licence: s.source.licence.split(' ')[0] }), 'idle') : '')
    + SK.learnedBadges(s).map(b => badge(t(b.key), b.tone)).join('') + `</div>
    ${s.description ? `<div class="chat-auto-dim">${escHtml(s.description)}</div>` : ''}
    ${use ? `<div class="chat-auto-dim">${escHtml(t(use.key, use.vars))}</div>` : ''}
    <div class="chat-form-actions chat-auto-actions">
      <label class="chat-check"><input type="checkbox" data-sk-c="enabled" data-id="${escHtml(s.id)}"${s.enabled ? ' checked' : ''}>
        ${escHtml(t('tab.chat.studio.sk.enabled'))}</label>
      <label class="chat-check">${escHtml(t('tab.chat.studio.sk.mode.label'))}
        <select data-sk-c="mode" data-id="${escHtml(s.id)}">` + modes + `</select></label>
      <label class="chat-check">${escHtml(t('tab.chat.studio.sk.scope.label'))}
        <select data-sk-c="scope" data-id="${escHtml(s.id)}">` + scopes + `</select></label>
      <label class="chat-check">${escHtml(t('tab.chat.studio.sk.target.label'))}
        <select data-sk-c="target" data-id="${escHtml(s.id)}">` + targetOptions(s.target || 'both') + `</select></label>` + def + `
      <span class="chat-grow"></span>` + acts.join('') + `</div></li>`;
}

function viewHtml(s) {
  const back = `<div class="chat-auto-row"><button type="button" class="btn" data-sk="back">← ${escHtml(t('tab.chat.studio.sub.skills'))}</button>
    <strong>${escHtml(s.name)}</strong></div>`;
  if (s.editable) return back + learnedNotes(s) + updateHtml(s) + formHtml(s) + filesHtml(s.files, [], s.id) + scriptsHtml(s) + versionsHtml(s);
  const src = s.source || {};
  const meta = [src.licence && t('tab.chat.studio.sk.licence', { licence: src.licence }),
    src.version && t('tab.chat.studio.sk.version', { version: src.version })].filter(Boolean);
  return back + `${s.description ? `<p class="chat-auto-dim">${escHtml(s.description)}</p>` : ''}
    ${meta.length ? `<p class="chat-auto-dim">${escHtml(meta.join(' · '))}</p>` : ''}
    ${src.url ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.source'))} <code class="chat-auto-mono">${escHtml(src.url)}</code></p>` : ''}
    <pre class="st-skill-body">${escHtml(s.body || '')}</pre>` + filesHtml(s.files, [], s.id) + scriptsHtml(s);
}

/** SPEC §184: the per-skill «Allow scripts» switch. Off until the owner says yes; Code and QuERI only. */
function scriptsHtml(s) {
  if (!s.has_scripts) return '';
  const names = (s.files || []).filter(f => f.script).map(f => f.path);
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.scripts.title'))}</h3>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.scripts.where'))}</p>
    <p class="chat-auto-dim"><code class="chat-auto-mono">${escHtml(names.slice(0, 8).join(', ') + (names.length > 8 ? ' …' : ''))}</code></p>
    <label class="chat-check"><input type="checkbox" data-sk-c="scripts" data-id="${escHtml(s.id)}"${s.scripts_ok ? ' checked' : ''}${s.editable ? '' : ' disabled'}${K.busy ? ' disabled' : ''}>
      ${escHtml(t('tab.chat.studio.sk.scripts.allow'))}</label>
    ${note(t(s.scripts_ok ? 'tab.chat.studio.sk.scripts.state_on' : 'tab.chat.studio.sk.scripts.state_off'), s.scripts_ok ? 'warn' : 'idle')}</section>`;
}

async function setScripts(id, enabled) {
  if (enabled && !confirm(t('tab.chat.studio.sk.scripts.confirm', { name: (K.cur && K.cur.name) || '' }))) { redraw(); return; }
  K.busy = true; redraw();
  try {
    K.cur = await assist(`/v1/skills/${enc(id)}/scripts`, { body: { enabled: !!enabled } });
    toast(t(enabled ? 'tab.chat.studio.sk.scripts.on' : 'tab.chat.studio.sk.scripts.off'));
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

/** SPEC §159: why ERI wrote it, and what to check in a candidate from another agent. */
function learnedNotes(s) {
  if (!s.learned) return '';
  const notes = (s.learned.notes || []).filter(n => ['hermes_tools', 'unused', 'long'].includes(n));
  return '<div class="chat-auto-row">' + SK.learnedBadges(s).map(b => badge(t(b.key), b.tone)).join('') + '</div>'
    + notes.map(n => note(t(`tab.chat.studio.sk.learn.note.${n}`), n === 'hermes_tools' ? 'warn' : 'idle')).join('');
}

/** SPEC §159: the versions of a skill of mine, newest first, each with «Ripristina». */
function versionsHtml(s) {
  const V = K.vers && K.vers.id === s.id ? K.vers.list : null;
  if (!V || V.length < 2) return '';
  const who = v => (v.by === 'eri' ? t('tab.chat.studio.sk.learn.by_eri') : t('tab.chat.studio.sk.learn.by_you'));
  const why = v => t(`tab.chat.studio.sk.learn.reason.${SK.LEARN_WHY.includes(v.reason) || ['created', 'edit', 'revert', 'undo'].includes(v.reason) ? v.reason : 'edit'}`);
  const line = v => escHtml(t('tab.chat.studio.sk.learn.version_line', {
    n: v.n, who: who(v), reason: why(v), date: new Date((v.at || 0) * 1000).toLocaleString(lang) }));
  const act = (v, i) => (i === 0 ? badge(t('tab.chat.studio.sk.learn.current'), 'ok')
    : `<button type="button" class="btn" data-sk="revert" data-id="${escHtml(s.id)}" data-n="${escHtml(String(v.n))}"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.learn.revert'))}</button>`);
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.learn.versions'))}</h3><ul class="st-agents">`
    + V.map((v, i) => '<li class="chat-auto-item"><div class="chat-auto-row"><span>' + line(v)
      + '</span><span class="chat-grow"></span>' + act(v, i) + '</div></li>').join('')
    + '</ul></section>';
}

function formHtml(s = null) {
  const v = s || { name: '', description: '', body: '', mode: 'on_request' };
  const modes = SK.MODES.map(m => `<option value="${escHtml(m)}"${v.mode === m ? ' selected' : ''}>${escHtml(t(`tab.chat.studio.sk.mode.${m}`))}</option>`).join('');
  const shared = !s && admin() ? `<label class="chat-check"><input type="checkbox" name="shared"> ${escHtml(t('tab.chat.studio.sk.shared'))}</label>
      <label class="chat-check"><input type="checkbox" name="default_on"> ${escHtml(t('tab.chat.studio.sk.default_on'))}</label>` : '';
  const head = s ? '' : `<div class="chat-auto-row"><button type="button" class="btn" data-sk="back">← ${escHtml(t('tab.chat.studio.sub.skills'))}</button>
    <strong>${escHtml(t('tab.chat.studio.sk.new'))}</strong></div>`;
  return head + `<form class="chat-form st-skill-form" data-st-form="skill" autocomplete="off">
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.f.name'))}</span><input name="name" maxlength="80" required value="${escHtml(v.name)}"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.f.description'))}</span><input name="description" maxlength="300" value="${escHtml(v.description || '')}">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.f.description_hint'))}</small></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.mode.label'))}</span><select name="mode">` + modes + `</select>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.f.mode_hint'))}</small></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.target.label'))}</span><select name="target">` + targetOptions(v.target || 'both') + `</select></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.f.body'))}</span>
        <textarea name="body" rows="14" maxlength="${escHtml(String((K.data.limits && K.data.limits.body) || 40000))}" required>${escHtml(v.body || '')}</textarea>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.f.body_hint'))}</small></label>` + shared + `
      <div class="chat-form-actions">
        <button type="button" class="btn" data-sk="back">${escHtml(t('common.cancel'))}</button>
        <span class="chat-grow"></span>
        <button class="btn btn--primary"${K.busy ? ' disabled' : ''}>${escHtml(t('common.save'))}</button>
      </div></form>`;
}

// ── import from a URL (SPEC §42.7) ───────────────────────────────────────────

const NOTE_KEYS = { scripts_ignored: 'tab.chat.studio.sk.imp.note_scripts',
  allowed_tools_ignored: 'tab.chat.studio.sk.imp.note_tools', no_licence: 'tab.chat.studio.sk.imp.note_licence',
  files_bundled: 'tab.chat.studio.sk.imp.note_files', files_skipped: 'tab.chat.studio.sk.imp.note_files_skipped',
  files_unavailable: 'tab.chat.studio.sk.imp.note_files_unavailable' };
const NOTE_WARN = ['no_licence', 'files_bundled', 'files_unavailable'];

/**
 * SPEC §184: the files a skill bundles. In a preview (`files` carry their
 * content) each opens in place for review; on a stored skill «Mostra» reads
 * one from the server. Always text in a <pre>: nothing is rendered or run.
 */
function filesHtml(files, skipped, skillId = '') {
  const list = files || [];
  const off = skipped || [];
  if (!list.length && !off.length) return '';
  const sum = SK.filesSummary(list);
  const open = K.file && K.file.id === skillId ? K.file : null;
  const row = f => {
    const head = `<code class="chat-auto-mono">${escHtml(f.path)}</code> <span class="chat-auto-dim">${escHtml(SK.fmtBytes(f.bytes))}</span>`;
    if (typeof f.content === 'string') {
      return '<li><details><summary>' + head + `</summary><pre class="st-skill-body">${escHtml(f.content)}</pre></details></li>`;
    }
    const shown = open && open.path === f.path;
    return '<li><div class="chat-auto-row">' + head + '<span class="chat-grow"></span>'
      + `<button type="button" class="btn" data-sk="file-open" data-id="${escHtml(skillId)}" data-path="${escHtml(f.path)}">${escHtml(t('tab.chat.studio.sk.files.open'))}</button></div>`
      + (shown ? `<pre class="st-skill-body">${escHtml(open.content == null ? t('tab.chat.studio.sk.files.loading') : open.content)}</pre>` : '')
      + '</li>';
  };
  const skippedHtml = off.length ? `<details><summary>${escHtml(t('tab.chat.studio.sk.files.skipped_title'))} (${escHtml(String(off.length))})</summary><ul>`
    + off.map(x => `<li><code class="chat-auto-mono">${escHtml(x.path)}</code> — ${escHtml(t(`tab.chat.studio.sk.files.reason.${SK.fileReason(x.reason)}`))}</li>`).join('')
    + '</ul></details>' : '';
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.files.title'))}</h3>`
    + (list.length ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.files.summary', { n: sum.n, size: SK.fmtBytes(sum.bytes) }))} · ${escHtml(t('tab.chat.studio.sk.files.hint'))}</p>`
      + '<ul class="st-skill-files">' + list.map(row).join('') + '</ul>' : '')
    + skippedHtml + '</section>';
}

async function openFile(id, path) {
  if (K.file && K.file.id === id && K.file.path === path) { K.file = null; redraw(); return; }
  K.file = { id, path, content: null }; redraw();
  try {
    const r = await assist(`/v1/skills/${enc(id)}/file?path=${enc(path)}`);
    if (K.file && K.file.id === id && K.file.path === path) K.file.content = r.content;
  } catch (e) { fail(e); K.file = null; }
  redraw();
}
const note = (text, tone) => `<p class="chat-auto-note" data-tone="${escHtml(tone || 'warn')}">${escHtml(text)}</p>`;

function previewHtml(pv) {
  const meta = [pv.licence ? t('tab.chat.studio.sk.licence', { licence: pv.licence }) : '',
    pv.version ? t('tab.chat.studio.sk.version', { version: pv.version }) : (pv.ref ? t('tab.chat.studio.sk.version', { version: pv.ref }) : ''),
    `sha256 ${String(pv.sha256 || '').slice(0, 12)}`].filter(Boolean);
  return `<section class="chat-gal-sec"><h3>${escHtml(pv.name)}</h3>
    ${pv.description ? `<p class="chat-auto-dim">${escHtml(pv.description)}</p>` : ''}
    <p class="chat-auto-dim">${escHtml(meta.join(' · '))}</p>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.source'))} <code class="chat-auto-mono">${escHtml(pv.source_url || '')}</code></p>`
    + (pv.notes || []).map(n => note(t(NOTE_KEYS[n] || 'tab.chat.studio.sk.imp.note_scripts'), NOTE_WARN.includes(n) ? 'warn' : 'idle')).join('')
    + note(t('tab.chat.studio.sk.imp.review'), 'idle') + `
    <pre class="st-skill-body">${escHtml(pv.body || '')}</pre></section>` + filesHtml(pv.files, pv.files_skipped);
}

function importHtml() {
  const I = K.imp || { url: '' };
  const head = `<div class="chat-auto-row"><button type="button" class="btn" data-sk="back">← ${escHtml(t('tab.chat.studio.sub.skills'))}</button>
    <strong>${escHtml(t('tab.chat.studio.sk.imp.title'))}</strong></div>`;
  let out = head + `<form class="chat-form st-skill-form" data-st-form="skill-import" autocomplete="off">
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.imp.url'))}</span>
        <input name="url" type="url" maxlength="2048" required placeholder="${escHtml(t('tab.chat.studio.sk.imp.url_placeholder'))}" value="${escHtml(I.url || '')}">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.imp.url_hint'))}</small></label>
      <div class="chat-form-actions"><span class="chat-grow"></span>
        <button class="btn"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.imp.preview'))}</button></div></form>`;
  if (!I.preview) return out;
  const pv = I.preview;
  const modes = SK.MODES.map(m => `<option value="${escHtml(m)}"${m === 'on_request' ? ' selected' : ''}${m === 'always' && !pv.fits_always ? ' disabled' : ''}>${escHtml(t(`tab.chat.studio.sk.mode.${m}`))}</option>`).join('');
  const shared = admin() ? `<label class="chat-check"><input type="checkbox" class="sk-imp-shared"> ${escHtml(t('tab.chat.studio.sk.shared'))}</label>
      <label class="chat-check"><input type="checkbox" class="sk-imp-default"> ${escHtml(t('tab.chat.studio.sk.default_on'))}</label>` : '';
  out += previewHtml(pv) + `<div class="chat-form st-skill-form">
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.mode.label'))}</span><select class="sk-imp-mode">` + modes + `</select></label>
      <label class="chat-check"><input type="checkbox" class="sk-imp-enabled"> ${escHtml(t('tab.chat.studio.sk.imp.enable_now'))}</label>` + shared + `
      <div class="chat-form-actions"><button type="button" class="btn" data-sk="back">${escHtml(t('common.cancel'))}</button>
        <span class="chat-grow"></span>
        <button type="button" class="btn btn--primary" data-sk="import-add"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.imp.add'))}</button></div></div>`;
  return out;
}

function updateHtml(s) {
  if (!s.source || !s.source.url) return '';
  const U = K.upd && K.upd.id === s.id ? K.upd : null;
  let out = `<div class="chat-auto-row"><span class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.source'))}
      <code class="chat-auto-mono">${escHtml(s.source.url)}</code></span><span class="chat-grow"></span>
      <button type="button" class="btn" data-sk="check-update" data-id="${escHtml(s.id)}"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.imp.check'))}</button></div>`;
  if (U && !U.changed) out += note(t('tab.chat.studio.sk.imp.up_to_date'), 'ok');
  if (U && U.changed) {
    out += previewHtml(U) + `<div class="chat-form-actions"><span class="chat-grow"></span>
      <button type="button" class="btn btn--primary" data-sk="apply-update" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.studio.sk.imp.apply'))}</button></div>`;
  }
  return out;
}

/** «Anteprima»: fetch and show the text; nothing is stored. */
export async function submitImport(form) {
  const url = String(new FormData(form).get('url') || '').trim();
  K.imp = { url, preview: null };
  K.busy = true; redraw();
  try { K.imp.preview = await assist('/v1/skills/import/preview', { body: { url } }); } catch (e) { fail(e); }
  K.busy = false; redraw();
}

async function importAdd() {
  const I = K.imp;
  if (!I || !I.preview) return;
  const q = sel => document.querySelector(sel);
  const body = { url: I.url, sha256: I.preview.sha256, mode: q('.sk-imp-mode')?.value || 'on_request',
    enabled: !!q('.sk-imp-enabled')?.checked, files_sha256: SK.reviewedFiles(I.preview) };
  if (admin() && q('.sk-imp-shared')?.checked) { body.shared = true; body.default_on = !!q('.sk-imp-default')?.checked; }
  K.busy = true; redraw();
  try {
    const s = await assist('/v1/skills/import', { body });
    toast(t('tab.chat.studio.sk.saved', { name: s.name }));
    K.page = 'list'; K.imp = null;
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

async function checkUpdate(id, apply = false) {
  K.busy = true; redraw();
  try {
    if (!apply) {
      K.upd = { id, ...(await assist(`/v1/skills/${enc(id)}/update`, { body: {} })) };
    } else {
      K.cur = await assist(`/v1/skills/${enc(id)}/update`, { body: { apply: true, sha256: K.upd.sha256, files_sha256: SK.reviewedFiles(K.upd) } });
      K.upd = null;
      toast(t('tab.chat.studio.sk.saved', { name: K.cur.name }));
      await load();
    }
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

// ── a whole repository / hub index as a catalog (SPEC §42.8.1, §42.9) ─────

const COL_NOTE_TONE = { contains_scripts: 'warn', risk_offensive: 'warn', licence_noncommercial: 'warn', licence_copyleft: 'warn',
  hidden_chars: 'warn', shell_pipe: 'warn', hub_sha_mismatch: 'warn', no_licence: 'warn', duplicate: 'idle' };

function scriptsPreviewHtml(s, ticked) {
  const sc = SK.folderScripts(s);
  const f = s.folder;
  const sum = f && !f.error && f.count
    ? '<div class="chat-auto-dim">' + escHtml(t('tab.chat.studio.sk.files.summary', { n: f.count, size: SK.fmtBytes(f.bytes) })) + '</div>' : '';
  if (!sc.n) return sum;
  const on = !!((K.col && K.col.scripts) || []).includes(s.path);
  return sum + note(t('tab.chat.studio.sk.scripts.warn', { n: sc.n, names: sc.names.join(', ') }), 'warn')
    + `<label class="chat-check"><input type="checkbox" data-sk-c="col-scripts" data-path="${escHtml(s.path)}"${on ? ' checked' : ''}${ticked ? '' : ' disabled'}>
      ${escHtml(t('tab.chat.studio.sk.scripts.allow_install'))}</label>`;
}

function colItemHtml(s, ticked) {
  const notes = (s.notes || []).map(n => badge(t(`tab.chat.studio.sk.col.note.${n}`), COL_NOTE_TONE[n] || 'idle')).join('');
  const meta = [t('tab.chat.studio.sk.col.tokens', { n: s.tokens || 0 }),
    s.licence ? t('tab.chat.studio.sk.licence', { licence: String(s.licence).split(' ')[0] }) : '',
    s.version ? t('tab.chat.studio.sk.version', { version: s.version }) : '',
    s.suggested_mode ? t('tab.chat.studio.sk.col.suggested', { mode: t(`tab.chat.studio.sk.mode.${s.suggested_mode}`) }) : '',
    s.targets ? t('tab.chat.studio.sk.col.targets', { targets: s.targets.join(' + ') }) : ''].filter(Boolean);
  const off = !!s.error || !!s.installed;
  return `<li class="chat-auto-item st-skill">
    <div class="chat-auto-row"><label class="chat-check"><input type="checkbox" data-sk-c="col-tick" data-path="${escHtml(s.path)}"
      ${ticked ? ' checked' : ''}${off ? ' disabled' : ''}> <strong>${escHtml(s.name)}</strong></label>`
    + (s.installed ? badge(t('tab.chat.studio.sk.col.installed'), 'ok') : '')
    + (s.error ? badge(t('tab.chat.studio.sk.col.error', { code: s.error }), 'warn') : '') + notes + `</div>
    ${s.description ? `<div class="chat-auto-dim">${escHtml(s.description)}</div>` : ''}
    <div class="chat-auto-dim">${escHtml(meta.join(' · '))} · <code class="chat-auto-mono">${escHtml(s.path)}</code></div>
    ` + scriptsPreviewHtml(s, ticked) + `
    ${s.excerpt ? `<details><summary>${escHtml(t('tab.chat.studio.sk.col.excerpt'))}</summary><pre class="st-skill-body">${escHtml(s.excerpt)}</pre></details>` : ''}
  </li>`;
}

function collectionHtml() {
  const C = K.col || { url: '', filter: '' };
  const head = `<div class="chat-auto-row"><button type="button" class="btn" data-sk="back">← ${escHtml(t('tab.chat.studio.sub.skills'))}</button>
    <strong>${escHtml(t('tab.chat.studio.sk.col.title'))}</strong></div>`;
  let out = head + `<form class="chat-form st-skill-form" data-st-form="skill-collection" autocomplete="off">
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.imp.url'))}</span>
        <input name="url" type="url" maxlength="2048" required placeholder="${escHtml(t('tab.chat.studio.sk.imp.url_placeholder'))}" value="${escHtml(C.url || '')}">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.col.url_hint'))}</small></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.col.filter'))}</span>
        <input name="filter" maxlength="120" value="${escHtml(C.filter || '')}">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.col.filter_hint'))}</small></label>
      <div class="chat-form-actions"><span class="chat-grow"></span>
        <button class="btn"${K.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.imp.preview'))}</button></div></form>`;
  if (C.result) {
    const r = C.result;
    out += note(t('tab.chat.studio.sk.col.done', { n: r.imported.length, skipped: r.skipped.length }), r.imported.length ? 'ok' : 'warn')
      + r.skipped.map(x => note(`${x.path}: ${t('tab.chat.studio.sk.col.error', { code: x.reason })}`, 'warn')).join('');
  }
  if (!C.preview) return out;
  const pv = C.preview;
  const ticked = new Set(C.ticked || []);
  const src = [pv.hub && pv.hub.name ? pv.hub.name : (pv.repo || pv.collection),
    pv.commit ? `commit ${String(pv.commit).slice(0, 12)}` : '',
    pv.licence ? t('tab.chat.studio.sk.licence', { licence: pv.licence }) : ''].filter(Boolean);
  out += `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.col.found', { n: pv.found }))}</h3>
    <p class="chat-auto-dim">${escHtml(src.join(' · '))}</p>`
    + (pv.truncated ? note(t('tab.chat.studio.sk.col.truncated', { max: pv.max, n: pv.found }), 'warn') : '')
    + agentsHtml(pv)
    + note(t('tab.chat.studio.sk.col.review'), 'idle') + `
    <div class="chat-auto-row"><span class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.col.ticked', { n: ticked.size, tokens: SK.tickedTokens(pv, [...ticked]) }))}</span>
      <span class="chat-grow"></span>
      <button type="button" class="btn" data-sk="col-all">${escHtml(t('tab.chat.studio.sk.col.tick_all'))}</button>
      <button type="button" class="btn" data-sk="col-none">${escHtml(t('tab.chat.studio.sk.col.tick_none'))}</button></div>
    <ul class="st-agents">` + pv.skills.map(s => colItemHtml(s, ticked.has(s.path))).join('') + '</ul></section>';
  const modes = [['', t(pv.kind === 'hub' ? 'tab.chat.studio.sk.col.mode_suggested' : 'tab.chat.studio.sk.mode.catalog')],
    ...SK.MODES.filter(m => m !== 'always' && (pv.kind === 'hub' || m !== 'catalog')).map(m => [m, t(`tab.chat.studio.sk.mode.${m}`)])]
    .map(([v, l]) => `<option value="${escHtml(v)}">${escHtml(l)}</option>`).join('');
  const shared = admin() ? `<label class="chat-check"><input type="checkbox" class="sk-col-shared"> ${escHtml(t('tab.chat.studio.sk.shared'))}</label>
      <label class="chat-check"><input type="checkbox" class="sk-col-default"> ${escHtml(t('tab.chat.studio.sk.default_on'))}</label>` : '';
  const addOff = K.busy || !ticked.size;
  out += `<div class="chat-form st-skill-form">
      <label class="chat-field"><span>${escHtml(t('tab.chat.studio.sk.mode.label'))}</span><select class="sk-col-mode">` + modes + `</select>
        <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.sk.col.mode_hint'))}</small></label>
      <label class="chat-check"><input type="checkbox" class="sk-col-enabled" checked> ${escHtml(t('tab.chat.studio.sk.imp.enable_now'))}</label>` + shared + `
      <div class="chat-form-actions"><button type="button" class="btn" data-sk="back">${escHtml(t('common.cancel'))}</button>
        <span class="chat-grow"></span>
        <button type="button" class="btn btn--primary" data-sk="col-add"${addOff ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.col.add', { n: ticked.size }))}</button></div></div>`;
  return out;
}

/** The hub's agents (§42.9.2): texts in my language, what each needs, «Installa». */
function agentsHtml(pv) {
  const list = (pv.hub && pv.hub.agent_list) || [];
  if (!list.length) return '';
  const done = (K.col && K.col.agentsDone) || {};
  return `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.studio.sk.col.agents_title', { n: list.length }))}</h3><ul class="st-agents">`
    + list.map(a => {
      const rq = a.requires || {};
      const needs = SK.agentNeeds(a);
      const lines = needs.map(x => note(t(`tab.chat.studio.sk.col.need.${x.key}`, x.vars), x.tone)).join('');
      const installed = done[a.id];
      const off = K.busy || !!a.error || !!installed;
      return `<li class="chat-auto-item st-skill">
        <div class="chat-auto-row"><strong>${escHtml(`${a.emoji || ''} ${a.name}`.trim())}</strong>`
        + badge(String(a.lang || '').toUpperCase(), 'idle')
        + (a.licence ? badge(t('tab.chat.studio.sk.licence', { licence: a.licence }), 'idle') : '')
        + (a.error ? badge(t('tab.chat.studio.sk.col.error', { code: a.error }), 'warn') : '')
        + (installed ? badge(t('tab.chat.studio.sk.col.agent_installed'), 'ok') : '') + `</div>
        ${a.description ? `<div class="chat-auto-dim">${escHtml(a.description)}</div>` : ''}` + lines
        + (rq.tool_servers || []).map(sv => note(`${sv.slug || sv.template}: ${sv.note || ''}`, 'idle')).join('')
        + (a.instructions ? `<details><summary>${escHtml(t('tab.chat.studio.sk.col.agent_instructions'))}</summary><pre class="st-skill-body">${escHtml(a.instructions)}</pre></details>` : '') + `
        <div class="chat-form-actions"><span class="chat-grow"></span>
          <button type="button" class="btn" data-sk="agent-install" data-id="${escHtml(a.id)}"${off ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.sk.col.agent_install'))}</button></div>
      </li>`;
    }).join('') + '</ul></section>';
}

async function agentInstall(id) {
  const C = K.col;
  const a = C && C.preview && ((C.preview.hub || {}).agent_list || []).find(x => x.id === id);
  if (!a) return;
  K.busy = true; redraw();
  try {
    const r = await assist('/v1/agents/hub/install', { body: { url: C.preview.url, commit: C.preview.commit || null,
      id, sha256: a.sha256, lang } });
    C.agentsDone = { ...(C.agentsDone || {}), [id]: r.agent && r.agent.id };
    toast(t('tab.chat.studio.sk.col.agent_done', { name: (r.agent && r.agent.name) || a.name }));
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

/** «Anteprima» of a collection: the per-skill review; nothing is stored. */
export async function submitCollection(form) {
  const f = new FormData(form);
  const url = String(f.get('url') || '').trim();
  const filter = String(f.get('filter') || '').trim();
  K.col = { url, filter, preview: null, ticked: [], scripts: [] };
  K.busy = true; redraw();
  try {
    const pv = await assist('/v1/skills/collection/preview', { body: { url, filter, lang } });
    K.col.preview = pv;
    K.col.ticked = pv.skills.filter(s => s.selected).map(s => s.path);
  } catch (e) { fail(e); }
  K.busy = false; redraw();
}

async function collectionAdd() {
  const C = K.col;
  if (!C || !C.preview) return;
  const q = sel => document.querySelector(sel);
  const body = SK.collectionBody(C.preview, C.ticked, { lang, mode: q('.sk-col-mode')?.value || '',
    enabled: !!q('.sk-col-enabled')?.checked, shared: admin() && !!q('.sk-col-shared')?.checked,
    defaultOn: !!q('.sk-col-default')?.checked, scripts: C.scripts || [] });
  if (body.error) { toast(t(body.error)); return; }
  K.busy = true; redraw();
  try {
    const r = await assist('/v1/skills/collection', { body });
    toast(t('tab.chat.studio.sk.col.done', { n: r.imported.length, skipped: r.skipped.length }));
    K.col = { url: C.url, filter: C.filter, preview: null, ticked: [], scripts: [], result: r };
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

async function bulkCollection(name, fields) {
  if (fields.delete) {
    const c = SK.byCollection((K.data.skills || []).filter(s => s.origin === 'personal')).collections.find(x => x.name === name);
    if (!c || !confirm(t('tab.chat.studio.sk.col.delete_confirm', { name, n: c.skills.length }))) return;
  }
  K.busy = true; redraw();
  try { await assist('/v1/skills/bulk', { body: { collection: name, ...fields } }); await load(); } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

// ── actions ─────────────────────────────────────────────────────────────────

function replace(v) {
  K.data.skills = K.data.skills.map(x => (x.id === v.id ? { ...x, ...v } : x));
}

async function setState(id, fields) {
  try {
    replace(await assist(`/v1/skills/${enc(id)}/state`, { method: 'PUT', body: fields }));
    await load();                       // in_prompt depends on every skill (budget)
  } catch (e) { fail(e); redraw(); }
}

async function setDefaultScope(scope) {
  try {
    await assist('/v1/skills/settings', { method: 'PUT', body: { default_scope: scope } });
    await load();
  } catch (e) { fail(e); redraw(); }
}

async function setDefault(id, on) {
  try { replace(await assist(`/v1/skills/${enc(id)}/default`, { method: 'PUT', body: { default_on: on } })); await load(); } catch (e) { fail(e); redraw(); }
}

async function open(id) {
  K.upd = null; K.vers = null; K.file = null;
  try { K.cur = await assist(`/v1/skills/${enc(id)}`); K.page = 'view'; redraw(); } catch (e) { fail(e); return; }
  if (!K.cur.editable) return;
  try { K.vers = { id, list: (await assist(`/v1/skills/${enc(id)}/versions`)).versions || [] }; redraw(); } catch { /* no history: nothing to show */ }
}

// ── procedural memory (SPEC §159) ───────────────────────────────────────────

async function undo(id) {
  const s = (K.data.skills || []).find(x => x.id === id);
  if (!s || !confirm(t(SK.undoConfirmKey(s), { name: s.name }))) return;
  K.busy = true; redraw();
  try {
    await assist(`/v1/skills/${enc(id)}/undo`, { body: {} });
    toast(t('tab.chat.studio.sk.learn.undone'));
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

async function revert(id, n) {
  if (!confirm(t('tab.chat.studio.sk.learn.revert_confirm', { n }))) return;
  K.busy = true; redraw();
  try {
    K.cur = await assist(`/v1/skills/${enc(id)}/revert`, { body: { n: Number(n) } });
    K.vers = { id, list: (await assist(`/v1/skills/${enc(id)}/versions`)).versions || [] };
    toast(t('tab.chat.studio.sk.saved', { name: K.cur.name }));
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; redraw(); }
}

async function exportSkills(which) {
  try {
    const res = await assist(`/v1/skills/export?which=${enc(which)}`, { raw: true });
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `eri-skills-${which}.zip`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { fail(e); }
}

async function setLearning(on) {
  try {
    const r = await assist('/v1/skills/settings', { method: 'PUT', body: { learn: on } });
    if (K.data) K.data.learning = r.learning;
    redraw();
  } catch (e) { fail(e); redraw(); }
}

async function setHubSuggest(on) {
  try {
    const r = await assist('/v1/skills/settings', { method: 'PUT', body: { hub_suggest: on } });
    if (K.data) K.data.hub_discovery = r.hub_discovery;
    redraw();
  } catch (e) { fail(e); redraw(); }
}

async function remove(id) {
  const s = (K.data.skills || []).find(x => x.id === id);
  if (!s || !confirm(t('tab.chat.studio.sk.delete_confirm', { name: s.name }))) return;
  try { await assist(`/v1/skills/${enc(id)}`, { method: 'DELETE' }); K.page = 'list'; K.cur = null; await load(); } catch (e) { fail(e); }
}

export async function submit(form) {
  const f = new FormData(form);
  const v = Object.fromEntries(f.entries());
  v.shared = f.get('shared') === 'on';
  v.default_on = f.get('default_on') === 'on';
  const editing = K.page === 'view' && K.cur && K.cur.editable;
  const body = SK.skillBody(v, { admin: admin(), creating: !editing, limits: K.data.limits });
  if (body.error) { toast(t(body.error)); return; }
  K.busy = true;
  try {
    if (editing) await assist(`/v1/skills/${enc(K.cur.id)}`, { method: 'PATCH', body });
    else await assist('/v1/skills', { body });
    toast(t('tab.chat.studio.sk.saved', { name: body.name }));
    K.page = 'list'; K.cur = null;
    await load();
  } catch (e) { fail(e); } finally { K.busy = false; }
}

/** Click inside the tab; true when handled. */
export function onClick(e) {
  const b = e.target.closest('[data-sk]');
  if (!b) return false;
  const id = b.dataset.id;
  switch (b.dataset.sk) {
    case 'new': K.page = 'form'; K.cur = null; redraw(); break;
    case 'import': K.page = 'import'; K.imp = null; K.cur = null; redraw(); break;
    case 'collection': K.page = 'collection'; K.col = null; K.cur = null; redraw(); break;
    case 'col-add': collectionAdd(); break;
    case 'agent-install': agentInstall(id); break;
    case 'col-all': if (K.col && K.col.preview) { K.col.ticked = K.col.preview.skills.filter(s => !s.error && !s.installed).map(s => s.path); redraw(); } break;
    case 'col-none': if (K.col) { K.col.ticked = []; redraw(); } break;
    case 'col-on': bulkCollection(b.dataset.col, { enabled: true }); break;
    case 'col-off': bulkCollection(b.dataset.col, { enabled: false }); break;
    case 'col-delete': bulkCollection(b.dataset.col, { delete: true }); break;
    case 'import-add': importAdd(); break;
    case 'check-update': checkUpdate(id); break;
    case 'apply-update': checkUpdate(id, true); break;
    case 'back': K.page = 'list'; K.cur = null; K.imp = null; K.upd = null; K.col = null; K.vers = null; redraw(); break;
    case 'view': open(id); break;
    case 'file-open': openFile(id, b.dataset.path || ''); break;
    case 'reset': setState(id, { reset: true }); break;
    case 'delete': remove(id); break;
    case 'undo': undo(id); break;
    case 'revert': revert(id, b.dataset.n); break;
    case 'export': exportSkills(b.dataset.which || 'mine'); break;
    default: return false;
  }
  return true;
}

/** Change of a toggle or select; true when handled. */
export function onChange(e) {
  const c = e.target.closest('[data-sk-c]');
  if (!c) return false;
  const id = c.dataset.id;
  if (c.dataset.skC === 'enabled') setState(id, { enabled: c.checked });
  else if (c.dataset.skC === 'mode') setState(id, { mode: c.value });
  else if (c.dataset.skC === 'scope') setState(id, { scope: c.value });
  else if (c.dataset.skC === 'target') setState(id, { target: c.value });
  else if (c.dataset.skC === 'side') { K.side = c.value; redraw(); }
  else if (c.dataset.skC === 'default-scope') setDefaultScope(c.value);
  else if (c.dataset.skC === 'learn') setLearning(c.checked);
  else if (c.dataset.skC === 'hub-suggest') setHubSuggest(c.checked);
  else if (c.dataset.skC === 'default') setDefault(id, c.checked);
  else if (c.dataset.skC === 'col-scripts' && K.col) {
    const set = new Set(K.col.scripts || []);
    if (c.checked) set.add(c.dataset.path); else set.delete(c.dataset.path);
    K.col.scripts = [...set];
    redraw();
  } else if (c.dataset.skC === 'scripts') setScripts(id, c.checked);
  else if (c.dataset.skC === 'col-tick' && K.col) {
    const set = new Set(K.col.ticked || []);
    if (c.checked) set.add(c.dataset.path); else set.delete(c.dataset.path);
    K.col.ticked = [...set];
    K.col.scripts = (K.col.scripts || []).filter(x => set.has(x));
    redraw();
  }
  return true;
}

/** Typing in the search box: hide the skills that do not match (no redraw, the focus stays). */
export function onInput(e) {
  const i = e.target.closest('[data-sk-i="search"]');
  if (!i) return false;
  K.q = i.value;
  const words = SK.fold(K.q).split(/\s+/).filter(Boolean);
  const root = i.closest('.st') || document;
  for (const li of root.querySelectorAll('li.st-skill[data-q]')) {
    const hay = li.dataset.q || '';
    li.hidden = !words.every(w => hay.includes(w)) || li.dataset.side === 'off';
  }
  return true;
}
