// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tool permissions — a section INSIDE an agent's edit screen (docs/brain-assist/SPEC.md §891).
 *
 * Every connected integration (MCP or OpenAPI tool server) is a row that opens into ALL its tools, each with a
 * three-state control: «Allow» (runs on its own), «Ask» (your phone or computer shows the approval card first, the
 * same card as for any change of data) and «Deny» (the agent does not even see the tool). A search box, bulk
 * buttons (all reads allow, all writes ask, reset) and badges (read, preview, write, destructive, always asks)
 * keep a list of 80 tools usable. A tool the safety floor keeps behind the card (it deletes, sends, pays, shares,
 * controls hardware, or the operator listed it) shows «Always asks» and a disabled «Allow», with the reason.
 *
 * The choices are YOURS (per person, per agent): another person using the same agent has their own. Each click is
 * saved at once and the screen is redrawn from the server's answer, so what is shown is what is in force. Shown only
 * when the catalogue says `autonomy.tool_modes`; no input here has a `name`, so the agent form never picks them up,
 * and Enter inside them never saves the agent. Every server string is escaped. Pure part: studio-toolmodes-model.js.
 *
 * Registered through js/chat/studio-panels.js (`registerSection`).
 */
import { t, d as fmtIn } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as M from './studio-toolmodes-model.js';

const enc = encodeURIComponent;
const F = { on: false };
let transport = rawAssist;
let errorText = e => String((e && e.message) || e);
const assist = (path, opts) => transport(path, opts);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.errorText) errorText = c.errorText;
}
function setCaps(caps) { F.on = M.available(caps); }
const visible = () => F.on;

const when = v => { try { return fmtIn(new Date(v), { dateStyle: 'short', timeStyle: 'short' }); } catch { return ''; } };

function html(agent) {
  return `<fieldset class="st-card tm-card"><legend>${escHtml(t('tab.chat.studio.tmodes.title'))}</legend>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.tmodes.hint'))}</p>
    <div data-tm-box="${escHtml(agent.id)}"><p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p></div></fieldset>`;
}

function toolHtml(tl) {
  const kind = M.kindOf(tl);
  const lockHtml = tl.locked ? `<span class="tm-badge" data-tone="lock" title="${escHtml(t(`tab.chat.studio.tmodes.lock.${M.lockKey(tl.locked)}`))}">${escHtml(t('tab.chat.studio.tmodes.always_asks'))}</span>` : '';
  const offHtml = tl.available === false || tl.offered === false
    ? `<span class="tm-badge" data-tone="dim">${escHtml(t(tl.available === false ? 'tab.chat.studio.tmodes.unavailable' : 'tab.chat.studio.tmodes.not_listed'))}</span>` : '';
  const btnsHtml = M.controls(tl).map(c => `<button type="button" class="tm-seg${c.on ? ' is-on' : ''}" data-tm="set" data-sel="${escHtml(tl.selector)}" data-mode="${escHtml(c.mode)}" aria-pressed="${c.on ? 'true' : 'false'}"${c.disabled ? ' disabled' : ''}>${escHtml(t(`tab.chat.studio.tmodes.mode.${c.mode}`))}</button>`).join('');
  const whyHtml = tl.ask_blocked ? `<small class="tm-why">${escHtml(t('tab.chat.studio.tmodes.ask_blocked'))}</small>` : (tl.locked && M.controls(tl)[0].disabled ? `<small class="tm-why">${escHtml(t(`tab.chat.studio.tmodes.lock.${M.lockKey(tl.locked)}`))}</small>` : '');
  const descHtml = tl.title || tl.description ? `<small class="tm-desc">${escHtml(tl.title || tl.description)}</small>` : '';
  return `<li class="tm-tool" data-mode="${escHtml(tl.mode)}"><div class="tm-info"><div class="tm-name"><code>${escHtml(tl.name)}</code>
      <span class="tm-badge" data-tone="${escHtml(kind)}">${escHtml(t(`tab.chat.studio.tmodes.kind.${kind}`))}</span>${lockHtml}${offHtml}</div>${descHtml}${whyHtml}</div>
    <div class="tm-seggroup" role="group" aria-label="${escHtml(tl.name)}">${btnsHtml}</div></li>`;
}

function serverHtml(s, searching) {
  const c = M.counts(s);
  const listHtml = s.tools.map(toolHtml).join('');
  const sum = t('tab.chat.studio.tmodes.counts', { n: s.tools.length, ask: c.ask, deny: c.deny });
  return `<details class="tm-server"${searching ? ' open' : ''}><summary><strong>${escHtml(s.name)}</strong>
    <span class="chat-auto-dim">${escHtml(sum)}</span></summary><ul class="tm-tools">${listHtml}</ul></details>`;
}

function mount(el, agent) {
  const box = el.querySelector('[data-tm-box]');
  if (!box) return;
  let view = null, q = '', hist = null, failed = '';
  const path = `/v1/agents/${enc(agent.id)}/tool-modes`;

  function draw() {
    if (failed) { box.innerHTML = `<p class="chat-auto-note" data-tone="err">${escHtml(failed)}</p>`; return; }
    if (!view) { return; }
    const shown = M.filterServers(view.servers, q);
    const searchHtml = `<input type="search" class="tm-q" data-tm="q" value="${escHtml(q)}" placeholder="${escHtml(t('tab.chat.studio.tmodes.search'))}" aria-label="${escHtml(t('tab.chat.studio.tmodes.search'))}">`;
    const bulkHtml = `<div class="st-row st-row--wrap tm-bulk"><button type="button" class="btn" data-tm="bulk" data-act="reads_allow">${escHtml(t('tab.chat.studio.tmodes.bulk.reads_allow'))}</button>
      <button type="button" class="btn" data-tm="bulk" data-act="writes_ask">${escHtml(t('tab.chat.studio.tmodes.bulk.writes_ask'))}</button>
      <button type="button" class="btn" data-tm="bulk" data-act="reset">${escHtml(t('tab.chat.studio.tmodes.bulk.reset'))}</button></div>`;
    const noteHtml = view.approvals_available ? '' : `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.studio.tmodes.no_approver'))}</p>`;
    const bodyHtml = !view.servers.length ? `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.tmodes.none'))}</p>`
      : (shown.length ? shown.map(s => serverHtml(s, !!q.trim())).join('') : `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.tmodes.no_match'))}</p>`);
    const rowsHtml = hist === null ? '' : (hist.length ? hist.map(x => `<li>${escHtml(M.historyLine(x, t, when))}</li>`).join('') : `<li class="chat-auto-dim">${escHtml(t('tab.chat.studio.tmodes.history_empty'))}</li>`);
    const histHtml = hist === null ? `<button type="button" class="btn tm-hist-btn" data-tm="history">${escHtml(t('tab.chat.studio.tmodes.history'))}</button>`
      : `<ul class="tm-hist">${rowsHtml}</ul>`;
    const keep = box.querySelector('[data-tm="q"]');
    const had = keep && document.activeElement === keep;
    box.innerHTML = `${noteHtml}${searchHtml}${bulkHtml}${bodyHtml}${histHtml}`;
    if (had) { const n = box.querySelector('[data-tm="q"]'); if (n) { n.focus(); n.setSelectionRange(q.length, q.length); } }
  }

  async function load() {
    try { view = await assist(path); failed = ''; } catch (e) { failed = errorText(e); }
    draw();
  }

  async function save(modes) {
    if (!Object.keys(modes).length) return;
    try {
      view = await assist(path, { method: 'PUT', body: M.putBody(modes) });
      hist = hist === null ? null : (await assist(`${path}/history`)).results;
      toast(t('tab.chat.studio.tmodes.saved'));
    } catch (e) {
      const k = M.errorKey(e);
      toast(k ? t(`tab.chat.studio.tmodes.err.${k}`) : errorText(e));
      await load();
      return;
    }
    draw();
  }

  const all = () => (view ? view.servers : []);
  el.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') e.preventDefault(); });
  el.addEventListener('input', e => { if (e.target && e.target.dataset && e.target.dataset.tm === 'q') { q = e.target.value; draw(); } });
  el.addEventListener('click', async e => {
    const b = e.target.closest && e.target.closest('[data-tm]');
    if (!b || b.dataset.tm === 'q') return;
    e.stopPropagation();
    if (b.dataset.tm === 'set') {
      const tool = all().flatMap(s => s.tools).find(x => x.selector === b.dataset.sel);
      const ch = M.change(tool, b.dataset.mode);
      if (ch) await save(ch);
    } else if (b.dataset.tm === 'bulk') {
      // over what the search shows: «all reads allow» on a filtered list means those reads
      await save(M.bulk(M.filterServers(all(), q), b.dataset.act));
    } else if (b.dataset.tm === 'history') {
      try { hist = (await assist(`${path}/history`)).results; } catch (err) { toast(errorText(err)); }
      draw();
    }
  });
  load();
}

export const section = { id: 'toolmodes', visible, configure, setCaps, html, mount };
