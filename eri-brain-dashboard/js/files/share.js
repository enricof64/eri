// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, public links: "Share with link" (a dialog) and the "Public links" section (my links, extend, new password, revoke, copy).
 * The server decides everything (who may, the limits, the scan); this file only asks, shows the answer and says why it failed.
 * Every interpolation goes through escHtml; labels through t(). The password is shown once and never stored: not in storage, not in the DOM
 * after the dialog closes.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';
import * as L from './share-model.js';

const BASE_KEY = 'eri.files.share_base';
const now = () => Math.floor(Date.now() / 1000);

/** The public address of the share page: a per-viewer convenience (local storage), else paired with this page's host. */
export function shareBase() {
  let stored = null;
  try { stored = localStorage.getItem(BASE_KEY); } catch { /* storage blocked: ask again */ }
  return L.cleanBase(stored) || L.deriveBase(location);
}
function saveBase(v) { try { localStorage.setItem(BASE_KEY, v); } catch { /* it only lasts while the page is open */ } }

/** One call to the share routes. Resolves `{ ok, status, body }`; a network failure is status 0, never a throw. */
export async function api(path = '', opts = {}) {
  try {
    const r = await fetch(`${L.SHARE_BASE}${path}`, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}) } });
    const body = await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}

/** What this server accepts (day range, the person's limits), read once per dialog; built-in range until an answer arrives or when none does. */
let CFG = L.readConfig(null);
let USAGE = null;
export async function loadConfig() {
  const r = await api('/config');
  CFG = L.readConfig(r.ok ? r.body : null);
  USAGE = r.ok ? r.body?.usage ?? null : null;
  return CFG;
}
export const config = () => CFG;

/** Whether the server has public links on (`GET /v1/share-links` is 404 while its switch is off). */
export async function probe() { const r = await api(''); return r.ok; }

const errText = r => t(L.errorKey(r.status, r.code));

function copyable(label, text) {
  return `<button type="button" data-copy="${escHtml(text)}">${escHtml(label)}</button>`;
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t('tab.files.link_copied')); } catch { toast(t('tab.files.link_copy_failed')); }
}

function scanHtml(link, long) {
  if (link.scan === 'unscanned') return `<span class="ef-chip ef-warn">${escHtml(t('tab.files.link_unscanned'))}</span>${long ? `<p class="ef-note">${escHtml(t('tab.files.link_unscanned_explain'))}</p>` : ''}`;
  return long ? `<span class="ef-chip">${escHtml(t('tab.files.link_scan_clean'))}</span>` : '';
}

const days = n => t('tab.files.link_days', { count: n, n });

// ---- create ------------------------------------------------------------------------------------------------------

/**
 * The create dialog for [items] (`[{id, name}]`) of [space]. Offline nothing is sent: the button stays off and the text says why.
 * `onDone` runs after a link was made (the list refreshes).
 */
export function openCreate(space, items, onDone = () => {}) {
  const dlg = document.createElement('dialog');
  dlg.className = 'ef-dlg';
  dlg.setAttribute('aria-labelledby', 'ef-lk-title');
  const title = items.length === 1 ? t('tab.files.link_create_for_name', { name: items[0].name }) : t('tab.files.link_create_for_items', { count: items.length });
  dlg.innerHTML = `<form method="dialog" class="ef-lk" id="ef-lk-form">
    <h2 id="ef-lk-title">${escHtml(title)}</h2>
    <p class="ef-note">${escHtml(t('tab.files.link_create_note'))}</p>
    <p class="ef-err" id="ef-lk-off" role="alert" hidden>${escHtml(t('tab.files.link_offline'))}</p>
    <label for="ef-lk-days">${escHtml(t('tab.files.link_expires_after'))}: <output id="ef-lk-dv">${escHtml(days(CFG.defaultDays))}</output></label>
    <input type="range" id="ef-lk-days" min="${Number(CFG.minDays)}" max="${Number(CFG.maxDays)}" step="1" value="${Number(CFG.defaultDays)}" aria-valuetext="${escHtml(days(CFG.defaultDays))}">
    <p class="ef-note" id="ef-lk-limits" hidden></p>
    <label class="ef-chk"><input type="checkbox" id="ef-lk-own"> ${escHtml(t('tab.files.link_password_own'))}</label>
    <p class="ef-note" id="ef-lk-gen">${escHtml(t('tab.files.link_password_generated'))}</p>
    <div id="ef-lk-pwrow" hidden>
      <label for="ef-lk-pw">${escHtml(t('tab.files.link_password_label'))}</label>
      <input type="text" id="ef-lk-pw" autocomplete="off" spellcheck="false" aria-describedby="ef-lk-pwerr">
      <p class="ef-err" id="ef-lk-pwerr" hidden>${escHtml(t('tab.files.link_password_short'))}</p></div>
    <label for="ef-lk-note">${escHtml(t('tab.files.link_note_label'))}</label>
    <textarea id="ef-lk-note" maxlength="${Number(L.MAX_NOTE)}" rows="2"></textarea>
    <label class="ef-chk"><input type="checkbox" id="ef-lk-view"> ${escHtml(t('tab.files.link_view_only'))}</label>
    <p class="ef-err" id="ef-lk-err" role="alert" hidden></p>
    <div class="ef-dlg-act"><button type="button" id="ef-lk-go">${escHtml(t('tab.files.link_make'))}</button>
      <button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div></form>
    <div id="ef-lk-ready" hidden></div>`;
  document.body.appendChild(dlg);
  const $ = id => dlg.querySelector(`#${id}`);
  const state = { busy: false };
  const offline = () => typeof navigator !== 'undefined' && navigator.onLine === false;
  const refresh = () => {
    const d = Number($('ef-lk-days').value);
    $('ef-lk-dv').textContent = days(d);
    $('ef-lk-days').setAttribute('aria-valuetext', days(d));
    const own = $('ef-lk-own').checked;
    $('ef-lk-pwrow').hidden = !own; $('ef-lk-gen').hidden = own;
    const short = own && $('ef-lk-pw').value.length < L.MIN_PASSWORD;
    $('ef-lk-pwerr').hidden = !(short && $('ef-lk-pw').value.length > 0);
    $('ef-lk-off').hidden = !offline();
    $('ef-lk-go').disabled = state.busy || offline() || short;
  };
  dlg.addEventListener('input', refresh);
  // the server's own range and the person's limits replace the built-in ones as soon as they arrive; until then the dialog works
  loadConfig().then(c => {
    const r = $('ef-lk-days');
    if (!r) return;
    r.max = String(c.maxDays);
    if (!state.touched) r.value = String(c.defaultDays);
    const notes = L.limitNotes(c, USAGE).map(([k, v]) => t(k, v));
    $('ef-lk-limits').hidden = notes.length === 0; $('ef-lk-limits').textContent = notes.join(' ');
    refresh();
  });
  dlg.addEventListener('input', () => { state.touched = true; }, { once: true });
  const onNet = () => refresh();
  window.addEventListener('online', onNet); window.addEventListener('offline', onNet);
  const close = () => { window.removeEventListener('online', onNet); window.removeEventListener('offline', onNet); try { dlg.close(); } catch { /* already closed */ } dlg.remove(); };
  dlg.addEventListener('click', e => { if (e.target.closest('[data-close]')) close(); });
  dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
  $('ef-lk-go').onclick = async () => {
    const own = $('ef-lk-own').checked;
    const req = { space, items: items.map(i => i.id), days: Number($('ef-lk-days').value), password: own ? $('ef-lk-pw').value : null, note: $('ef-lk-note').value, viewOnly: $('ef-lk-view').checked };
    const bad = L.problem(req, CFG.maxDays);
    if (bad) { $('ef-lk-err').hidden = false; $('ef-lk-err').textContent = t(`tab.files.link_bad_${bad}`, { max: CFG.maxDays }); return; }
    $('ef-lk-err').hidden = true; state.busy = true; refresh();
    const r = await api('', { method: 'POST', body: JSON.stringify(L.createBody(req)) });
    state.busy = false; refresh();
    if (!r.ok) { $('ef-lk-err').hidden = false; $('ef-lk-err').textContent = errText(r); return; }
    showReady($('ef-lk-ready'), $('ef-lk-form'), r.body, close);
    onDone();
  };
  refresh();
  dlg.showModal();
  return { close };
}

/** The answer: the link and the password (once), the expiry and the scan label. The password leaves the page with the dialog. */
function showReady(host, form, made, close) {
  form.hidden = true; host.hidden = false;
  const base = shareBase();
  const url = L.createdUrl(base, made);
  const scanBlockHtml = scanHtml(made, true);
  const urlHtml = url
    ? `<p><code class="ef-code">${escHtml(url)}</code></p>${copyable(t('tab.files.link_copy_link'), url)}`
    : `<p class="ef-note">${escHtml(t('tab.files.link_no_base'))}</p>
       <label for="ef-lk-base">${escHtml(t('tab.files.link_base_label'))}</label><input type="text" id="ef-lk-base" autocomplete="off" placeholder="${escHtml(t('tab.files.link_base_placeholder'))}">
       <p class="ef-err" id="ef-lk-base-err" hidden>${escHtml(t('tab.files.link_base_invalid'))}</p><button type="button" id="ef-lk-base-save">${escHtml(t('tab.files.link_base_save'))}</button>`;
  const pwHtml = made.password
    ? `<p class="ef-note">${escHtml(t('tab.files.link_password_once'))}</p><p><code class="ef-code" id="ef-lk-newpw">${escHtml(made.password)}</code></p>${copyable(t('tab.files.link_copy_password'), made.password)}` : '';
  host.innerHTML = `<h2>${escHtml(t('tab.files.link_ready_title'))}</h2><div id="ef-lk-urlbox">${urlHtml}</div>${pwHtml}
    <p class="ef-note">${escHtml(t('tab.files.link_valid_until', { date: L.dateOf(made.expires) }))}</p>
    <div>${scanBlockHtml}</div>
    <div class="ef-dlg-act"><button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div>`;
  host.onclick = e => {
    const c = e.target.closest('[data-copy]');
    if (c) { copy(c.dataset.copy); return; }
    if (e.target.closest('[data-close]')) { host.innerHTML = ''; close(); return; }
    if (e.target.id === 'ef-lk-base-save') {
      const v = L.cleanBase(host.querySelector('#ef-lk-base').value);
      if (!v) { host.querySelector('#ef-lk-base-err').hidden = false; return; }
      saveBase(v);
      const u = L.createdUrl(v, made);
      host.querySelector('#ef-lk-urlbox').innerHTML = `<p><code class="ef-code">${escHtml(u)}</code></p>${copyable(t('tab.files.link_copy_link'), u)}`;
    }
  };
}

// ---- my links ----------------------------------------------------------------------------------------------------

/** The "Public links" section: the links of the person and of the spaces they manage. Returns `{ destroy }`. */
export function mountLinks(host) {
  const S = { links: [], dead: false, notice: '' };
  host.innerHTML = `<div class="ef-links"><p class="ef-note">${escHtml(t('tab.files.links_note'))}</p>
    <p class="ef-err" id="ef-ln-err" role="alert" hidden></p><div id="ef-ln-list" aria-live="polite"></div>
    <dialog class="ef-dlg" id="ef-ln-dlg" aria-labelledby="ef-ln-dt"></dialog></div>`;
  const $ = id => host.querySelector(`#${id}`);
  const say = r => { const e = $('ef-ln-err'); e.hidden = !r; e.textContent = r ? errText(r) : ''; };

  async function load() {
    $('ef-ln-list').innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`;
    const [r] = await Promise.all([api(''), loadConfig()]);
    if (S.dead) return;
    if (!r.ok) {
      $('ef-ln-list').innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.links_failed'))}</div><button type="button" id="ef-ln-retry">${escHtml(t('tab.files.link_retry'))}</button>`;
      $('ef-ln-retry').onclick = load; say(r); return;
    }
    say(null);
    S.links = Array.isArray(r.body?.shares) ? r.body.shares : [];
    draw();
  }

  /** With no public address nothing can be copied: ask for it here too, not only after a creation. */
  function baseForm() {
    return `<div class="ef-lk"><p class="ef-note">${escHtml(t('tab.files.link_no_base'))}</p>
      <label for="ef-ln-base">${escHtml(t('tab.files.link_base_label'))}</label><input type="text" id="ef-ln-base" autocomplete="off" placeholder="${escHtml(t('tab.files.link_base_placeholder'))}">
      <p class="ef-err" id="ef-ln-base-err" hidden>${escHtml(t('tab.files.link_base_invalid'))}</p><div><button type="button" id="ef-ln-base-save">${escHtml(t('tab.files.link_base_save'))}</button></div></div>`;
  }

  function draw() {
    const base = shareBase();
    const n = now();
    if (!S.links.length) { $('ef-ln-list').innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.links_empty'))}</div>`; return; }
    const askBase = !base && S.links.some(l => L.stateOf(l, n) === 'active' && !L.cleanBase(l.share_base));
    const rowsHtml = S.links.map(l => {
      const st = L.stateOf(l, n);
      const s = L.statsOf(l);
      const when = st === 'active' ? t('tab.files.link_expires_in', { days: days(L.daysLeft(l.expires, n)), date: L.dateOf(l.expires) }) : t('tab.files.link_ended_on', { date: L.dateOf(l.expires) });
      const url = L.linkUrl(base, l);
      const actsHtml = st !== 'active' ? '' : [
        url ? copyable(t('tab.files.link_copy_link'), url) : '',
        L.canExtend(l, n, CFG.maxDays) ? `<button type="button" data-act="extend" data-id="${escHtml(l.id)}">${escHtml(t('tab.files.link_extend'))}</button>` : '',
        `<button type="button" data-act="pw" data-id="${escHtml(l.id)}">${escHtml(t('tab.files.link_regenerate'))}</button>`,
        `<button type="button" data-act="revoke" data-id="${escHtml(l.id)}">${escHtml(t('tab.files.link_revoke'))}</button>`,
      ].join(' ');
      const scanRowHtml = scanHtml(l, false);
      const held = L.isHeld(l, n);
      const heldHtml = held ? `<span class="ef-chip ef-warn">${escHtml(t('tab.files.link_held'))}</span>` : '';
      const heldNoteHtml = held ? `<p class="ef-note">${escHtml(t('tab.files.link_held_explain', { date: L.stampOf(l.reported_at) }))}</p>` : '';
      const releaseHtml = held ? `<button type="button" data-act="release" data-id="${escHtml(l.id)}">${escHtml(t('tab.files.link_release'))}</button> ` : '';
      const reportHtml = `<button type="button" data-act="report" data-id="${escHtml(l.id)}">${escHtml(t('tab.files.link_report'))}</button>`;
      return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(l.title || l.id)}</span>
        <span class="ef-chip" data-state="${escHtml(st)}">${escHtml(t(`tab.files.link_state_${st}`))}</span> ${scanRowHtml} ${heldHtml}</div>${heldNoteHtml}
        <div class="ef-meta">${escHtml(when)}</div>
        <div class="ef-meta">${escHtml(t('tab.files.link_stats', { downloads: s.downloads, failed: s.failed, entries: s.entries, size: M.fmtSize(s.bytes) }))}${l.space ? ` · ${escHtml(t('tab.files.link_from_space', { space: l.space }))}` : ''}</div>
        <div class="ef-acts">${releaseHtml}${actsHtml}${actsHtml ? ' ' : ''}${reportHtml}</div></li>`;
    }).join('');
    $('ef-ln-list').innerHTML = `${askBase ? baseForm() : ''}<ul class="ef-list">${rowsHtml}</ul>`;
  }

  /** A small modal question: confirm (a revoke, a new password) or pick a number of days (extend). */
  function ask(bodyHtml, onOk) {
    const dlg = $('ef-ln-dlg');
    dlg.innerHTML = `<form method="dialog" class="ef-lk">${bodyHtml}<div class="ef-dlg-act"><button type="button" data-ok>${escHtml(t('tab.files.link_ok'))}</button><button type="button" data-no>${escHtml(t('tab.files.link_cancel'))}</button></div></form>`;
    dlg.onclick = e => { if (e.target.closest('[data-no]')) dlg.close(); else if (e.target.closest('[data-ok]')) { const v = onOk(dlg); if (v !== false) dlg.close(); } };
    dlg.oncancel = () => dlg.close();
    dlg.showModal();
    dlg.querySelector('[data-no]').focus();
  }

  async function patch(l, body) {
    const r = await api(`/${encodeURIComponent(l.id)}`, { method: 'PATCH', body: JSON.stringify(body) });
    if (!r.ok) say(r); else say(null);
    if (r.ok && r.body?.password) showNewPassword(l, r.body.password);
    load();
  }
  function showNewPassword(l, pw) {
    const dlg = $('ef-ln-dlg');
    dlg.innerHTML = `<div class="ef-lk"><h2 id="ef-ln-dt">${escHtml(l.title || l.id)}</h2><p class="ef-note">${escHtml(t('tab.files.link_password_once'))}</p>
      <p><code class="ef-code">${escHtml(pw)}</code></p>${copyable(t('tab.files.link_copy_password'), pw)}
      <div class="ef-dlg-act"><button type="button" data-no>${escHtml(t('tab.files.close'))}</button></div></div>`;
    dlg.onclick = e => { const c = e.target.closest('[data-copy]'); if (c) copy(c.dataset.copy); else if (e.target.closest('[data-no]')) { dlg.innerHTML = ''; dlg.close(); } };
    dlg.oncancel = () => { dlg.innerHTML = ''; dlg.close(); };
    dlg.showModal();
  }

  /** The access report of one link: how often it was opened, the recent events and the audit trail. Best effort, not evidence. */
  async function showReport(l) {
    const dlg = $('ef-ln-dlg');
    dlg.innerHTML = `<div class="ef-lk"><h2 id="ef-ln-dt">${escHtml(t('tab.files.link_report_title', { title: l.title || l.id }))}</h2><div id="ef-rp-body" aria-live="polite"><div class="ef-empty">${escHtml(t('tab.files.loading'))}</div></div>
      <div class="ef-dlg-act"><button type="button" data-no>${escHtml(t('tab.files.close'))}</button></div></div>`;
    dlg.onclick = e => { if (e.target.closest('[data-no]')) { dlg.innerHTML = ''; dlg.close(); } };
    dlg.oncancel = () => { dlg.innerHTML = ''; dlg.close(); };
    dlg.showModal();
    const r = await api(`/${encodeURIComponent(l.id)}/report`);
    const box = dlg.querySelector('#ef-rp-body');
    if (!box) return;
    if (!r.ok) { box.innerHTML = `<p class="ef-err" role="alert">${escHtml(errText(r))}</p>`; return; }
    const rep = L.readReport(r.body);
    const eventsHtml = rep.events.map(ev => `<li class="ef-meta">${escHtml(`${L.stampOf(ev.ts)} · ${t(`tab.files.link_ev_${ev.kind}`, null, ev.kind)}${ev.entry !== null ? ` · #${ev.entry}` : ''}${ev.client ? ` · ${ev.client}` : ''}`)}</li>`).join('');
    const auditHtml = rep.audit.map(a => `<li class="ef-meta">${escHtml(`${L.stampOf(a.ts)} · ${a.actor} · ${t(`tab.files.link_op_${a.op}`, null, a.op)}${a.detail ? ` · ${a.detail}` : ''}`)}</li>`).join('');
    const statsHtml = rep.available
      ? `<p>${escHtml(t('tab.files.link_report_stats', { downloads: rep.downloads, zips: rep.zips, failed: rep.failed }))}</p>
         ${rep.last ? `<p class="ef-meta">${escHtml(t('tab.files.link_report_last', { date: L.stampOf(rep.last) }))}</p>` : ''}
         ${rep.events.length ? `<h3>${escHtml(t('tab.files.link_report_events'))}</h3><ul class="ef-list">${eventsHtml}</ul>` : `<p class="ef-note">${escHtml(t('tab.files.link_report_no_events'))}</p>`}`
      : `<p class="ef-note">${escHtml(t('tab.files.link_report_unavailable'))}</p>`;
    box.innerHTML = `${statsHtml}<p class="ef-note">${escHtml(t('tab.files.link_report_note'))}</p>
      ${rep.audit.length ? `<h3>${escHtml(t('tab.files.link_report_audit'))}</h3><ul class="ef-list">${auditHtml}</ul>` : ''}`;
  }

  host.addEventListener('click', e => {
    if (e.target.id === 'ef-ln-base-save') {
      const v = L.cleanBase(host.querySelector('#ef-ln-base').value);
      if (!v) { host.querySelector('#ef-ln-base-err').hidden = false; return; }
      saveBase(v); draw(); return;
    }
    const c = e.target.closest('#ef-ln-list [data-copy]');
    if (c) { copy(c.dataset.copy); return; }
    const b = e.target.closest('#ef-ln-list [data-act]');
    if (!b) return;
    const l = S.links.find(x => x.id === b.dataset.id);
    if (!l) return;
    if (b.dataset.act === 'report') { showReport(l); return; }
    if (b.dataset.act === 'release') {
      ask(`<h2 id="ef-ln-dt">${escHtml(t('tab.files.link_release'))}</h2><p>${escHtml(t('tab.files.link_release_confirm', { title: l.title || l.id }))}</p>`,
        async () => { const r = await api(`/${encodeURIComponent(l.id)}/release`, { method: 'POST' }); say(r.ok ? null : r); if (r.ok) toast(t('tab.files.link_released')); load(); });
      return;
    }
    if (b.dataset.act === 'revoke') ask(`<h2 id="ef-ln-dt">${escHtml(t('tab.files.link_revoke'))}</h2><p>${escHtml(t('tab.files.link_revoke_confirm', { title: l.title || l.id }))}</p>`,
      async () => { const r = await api(`/${encodeURIComponent(l.id)}`, { method: 'DELETE' }); say(r.ok ? null : r); load(); });
    else if (b.dataset.act === 'pw') ask(`<h2 id="ef-ln-dt">${escHtml(t('tab.files.link_regenerate'))}</h2><p>${escHtml(t('tab.files.link_regenerate_confirm'))}</p>`, () => { patch(l, { regenerate_password: true }); });
    else if (b.dataset.act === 'extend') {
      const min = L.minExtendDays(l, now());
      ask(`<h2 id="ef-ln-dt">${escHtml(t('tab.files.link_extend_title', { title: l.title || l.id }))}</h2>
        <label for="ef-ex-d">${escHtml(t('tab.files.link_expiry_slider'))}: <output id="ef-ex-v"></output></label>
        <input type="range" id="ef-ex-d" min="${Number(min)}" max="${Number(CFG.maxDays)}" step="1" value="${Number(min)}"><p class="ef-note">${escHtml(t(L.extendNoteKey(l)))}</p>`,
      dlg => { patch(l, { days: Number(dlg.querySelector('#ef-ex-d').value) }); });
      const r = $('ef-ln-dlg').querySelector('#ef-ex-d'), o = $('ef-ln-dlg').querySelector('#ef-ex-v');
      const upd = () => { const d = Number(r.value); o.textContent = `${days(d)} (${L.dateOf(now() + d * L.DAY)})`; r.setAttribute('aria-valuetext', o.textContent); };
      r.oninput = upd; upd();
    }
  });
  load();
  return { destroy() { S.dead = true; }, reload: load };
}
