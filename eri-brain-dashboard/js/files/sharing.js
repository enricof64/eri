// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Shared" section and the "Share with people" dialog: what others gave me (and open it), what I gave and to whom,
 * the offers waiting for my answer and the ones I sent, my devices, and the members of a space or a folder.
 * The server decides everything (who may, what a role means); this file asks, shows the answer and says why it failed.
 * Every interpolation goes through escHtml; labels through t(). A device token is shown once, in its dialog, and never stored.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';
import * as L from './sharing-model.js';
import { dateOf } from './share-model.js';

/** One call to a Files route. Resolves `{ ok, status, body, code }`; a network failure is status 0, never a throw. */
export async function call(url, opts = {}) {
  try {
    const r = await fetch(url, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}) } });
    const body = r.status === 204 ? null : await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}
const errText = r => t(L.errorKey(r.status, r.code));

/** Whether folder sharing is on (`GET /v1/files/shared` is 404 while the server's switch is off). */
export async function probe() { const r = await call(L.SHARED_URL); return r.ok; }

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t('tab.files.sh_copied')); } catch { toast(t('tab.files.sh_copy_failed')); }
}

const chips = text => `<span class="ef-chip">${escHtml(text)}</span>`;
const roleName = role => t(`tab.files.sh_role_${role}`, null, role);
const kindName = kind => t(`tab.files.sh_kind_${kind}`, null, kind);

// ---- the "Shared" section -------------------------------------------------------------------------------------------------

/**
 * The section. `opts.spaces` are the spaces of the page (for the device scope and the "manage" entry point), `opts.onOpen(space, start)`
 * opens a shared place in Browse. Returns `{ destroy, reload }`.
 */
export function mountSharing(host, opts = {}) {
  const S = { dead: false, seq: 0, shared: null, folderSharing: true, offers: { received: [], sent: [] }, devices: [] };
  host.innerHTML = `<div class="ef-sh">
    <p class="ef-err" id="ef-sh-err" role="alert" hidden></p>
    <section class="ef-sh-block" aria-labelledby="ef-sh-h-in"><h2 id="ef-sh-h-in">${escHtml(t('tab.files.sh_inbox'))}</h2><div id="ef-sh-in" aria-live="polite"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-sh-h-with"><h2 id="ef-sh-h-with">${escHtml(t('tab.files.sh_with_me'))}</h2><div id="ef-sh-with"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-sh-h-by"><h2 id="ef-sh-h-by">${escHtml(t('tab.files.sh_by_me'))}</h2><div id="ef-sh-by"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-sh-h-sent"><h2 id="ef-sh-h-sent">${escHtml(t('tab.files.sh_sent'))}</h2><div id="ef-sh-sent"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-sh-h-dev"><h2 id="ef-sh-h-dev">${escHtml(t('tab.files.sh_devices'))}</h2><p class="ef-note">${escHtml(t('tab.files.sh_devices_note'))}</p>
      <div class="ef-acts"><button type="button" data-act="dev-new">${escHtml(t('tab.files.sh_dev_new'))}</button></div><div id="ef-sh-dev"></div></section></div>`;
  const $ = id => host.querySelector(`#${id}`);
  const say = r => { const e = $('ef-sh-err'); e.hidden = !r; e.textContent = r ? errText(r) : ''; };
  const note = key => `<div class="ef-empty">${escHtml(t(key))}</div>`;

  function drawInbox() {
    const rowsHtml = S.offers.received.map(o => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(o.name)}</span>
        ${chips(kindName(o.kind))} ${chips(roleName(o.role))}</div>
      <div class="ef-meta">${escHtml(t('tab.files.sh_from', { person: o.from }))}${o.expires ? ` · ${escHtml(t('tab.files.sh_until', { date: dateOf(o.expires) }))}` : ''}</div>
      <div class="ef-acts"><button type="button" data-act="accept" data-id="${escHtml(String(o.id))}">${escHtml(t('tab.files.sh_accept'))}</button>
        <button type="button" data-act="decline" data-id="${escHtml(String(o.id))}">${escHtml(t('tab.files.sh_decline'))}</button></div></li>`).join('');
    $('ef-sh-in').innerHTML = S.offers.received.length ? `<ul class="ef-list">${rowsHtml}</ul>` : note('tab.files.sh_inbox_empty');
  }
  /** A folder or a space opens in Browse; one shared file has only its content (a download link, same origin). */
  const openFor = (x, i) => L.isFile(x)
    ? `<a class="ef-btnlike" href="${escHtml(L.contentHref(x))}" download="${escHtml(x.name)}">${escHtml(t('tab.files.sh_download'))}</a>`
    : `<button type="button" data-act="open" data-i="${escHtml(String(i))}">${escHtml(t('tab.files.sh_open'))}</button>`;
  function drawWith() {
    if (!S.shared) { $('ef-sh-with').innerHTML = note('tab.files.sh_folders_off'); return; }
    const rowsHtml = S.shared.withMe.map((x, i) => {
      const openHtml = openFor(x, i);
      return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(x.name)}</span>
        ${chips(kindName(x.kind))} ${chips(roleName(x.role))}</div>
      <div class="ef-meta">${escHtml(t('tab.files.sh_owner', { person: x.owner, space: x.space }))}</div>
      <div class="ef-acts">${openHtml}</div></li>`;
    }).join('');
    $('ef-sh-with').innerHTML = S.shared.withMe.length ? `<ul class="ef-list">${rowsHtml}</ul>` : note('tab.files.sh_with_empty');
  }
  function drawBy() {
    if (!S.shared) { $('ef-sh-by').innerHTML = note('tab.files.sh_folders_off'); return; }
    const rowsHtml = S.shared.byMe.map((x, i) => {
      const peopleHtml = x.members.map(m => chip(`${m.member} · ${roleName(m.role)}`)).join(' ');
      return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(x.name)}</span>${chips(kindName(x.kind))}</div>
        <div class="ef-row-main">${peopleHtml}</div>
        <div class="ef-acts"><button type="button" data-act="manage" data-i="${escHtml(String(i))}">${escHtml(t('tab.files.sh_manage'))}</button></div></li>`;
    }).join('');
    $('ef-sh-by').innerHTML = S.shared.byMe.length ? `<ul class="ef-list">${rowsHtml}</ul>` : note('tab.files.sh_by_empty');
  }
  function drawSent() {
    const rowsHtml = S.offers.sent.map(o => {
      const withdrawHtml = L.canWithdraw(o) ? `<div class="ef-acts"><button type="button" data-act="withdraw" data-id="${escHtml(String(o.id))}">${escHtml(t('tab.files.sh_withdraw'))}</button></div>` : '';
      return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(o.name)}</span>
        ${chips(t('tab.files.sh_to', { person: o.member }))} ${chips(roleName(o.role))} <span class="ef-chip" data-state="${escHtml(o.status)}">${escHtml(t(`tab.files.sh_status_${o.status}`, null, o.status))}</span></div>
      ${withdrawHtml}</li>`;
    }).join('');
    $('ef-sh-sent').innerHTML = S.offers.sent.length ? `<ul class="ef-list">${rowsHtml}</ul>` : note('tab.files.sh_sent_empty');
  }
  function drawDevices() {
    const rowsHtml = S.devices.map(d => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(d.name)}</span>
        <span class="ef-chip" data-state="${escHtml(d.state)}">${escHtml(t(`tab.files.sh_dev_${d.state}`))}</span>${d.readonly ? ` ${chips(t('tab.files.sh_dev_readonly'))}` : ''}</div>
      <div class="ef-meta">${escHtml(d.scope)}${d.lastUsed ? ` · ${escHtml(t('tab.files.sh_dev_used', { date: dateOf(d.lastUsed) }))}` : ` · ${escHtml(t('tab.files.sh_dev_never'))}`}${d.expires ? ` · ${escHtml(t('tab.files.sh_until', { date: dateOf(d.expires) }))}` : ''}</div>
      ${d.state === 'active' ? `<div class="ef-acts"><button type="button" data-act="dev-revoke" data-id="${escHtml(String(d.id))}">${escHtml(t('tab.files.sh_dev_revoke'))}</button></div>` : ''}</li>`).join('');
    $('ef-sh-dev').innerHTML = S.devices.length ? `<ul class="ef-list">${rowsHtml}</ul>` : note('tab.files.sh_dev_empty');
  }

  async function load() {
    const my = ++S.seq;
    for (const id of ['ef-sh-in', 'ef-sh-with', 'ef-sh-by', 'ef-sh-sent', 'ef-sh-dev']) $(id).innerHTML = note('tab.files.loading');
    const [sh, of, dv] = await Promise.all([call(L.SHARED_URL), call(L.OFFERS_URL), call(L.DEVICES_URL)]);
    if (S.dead || my !== S.seq) return;
    S.shared = sh.ok ? L.readShared(sh.body) : null;
    if (of.ok) S.offers = L.readOffers(of.body);
    if (dv.ok) S.devices = L.readDevices(dv.body);
    // folder sharing off answers 404 on /shared only: that is a state, not an error; anything else is shown
    say([sh.status === 404 ? null : sh, of, dv].find(r => r && !r.ok) || null);
    drawInbox(); drawWith(); drawBy(); drawSent(); drawDevices();
    if (!of.ok) { $('ef-sh-in').innerHTML = note('tab.files.unavailable'); $('ef-sh-sent').innerHTML = note('tab.files.unavailable'); }
    if (!dv.ok) $('ef-sh-dev').innerHTML = note('tab.files.unavailable');
    if (!sh.ok && sh.status !== 404) { $('ef-sh-with').innerHTML = note('tab.files.unavailable'); $('ef-sh-by').innerHTML = note('tab.files.unavailable'); }
  }

  async function answer(id, action) {
    const r = await call(L.offerUrl(id, action), { method: 'POST' });
    if (!r.ok) say(r); else { say(null); toast(t(action === 'accept' ? 'tab.files.sh_accepted' : 'tab.files.sh_declined')); }
    load();
  }

  host.addEventListener('click', async e => {
    const b = e.target.closest('button[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'accept' || act === 'decline') { b.disabled = true; answer(b.dataset.id, act); }
    else if (act === 'withdraw') {
      b.disabled = true;
      const r = await call(L.offerUrl(b.dataset.id), { method: 'DELETE' });
      say(r.ok ? null : r); load();
    } else if (act === 'open') {
      const x = S.shared?.withMe[+b.dataset.i];
      if (x && opts.onOpen) { const o = L.openTarget(x); opts.onOpen(o.space, o.start); }
    } else if (act === 'manage') {
      const x = S.shared?.byMe[+b.dataset.i];
      if (x) openPeople(x.space, { id: x.item, name: x.name, kind: x.kind }, { onDone: load, ownScope: scopeOf(x.space) });
    } else if (act === 'dev-revoke') {
      b.disabled = true;
      const r = await call(L.deviceUrl(b.dataset.id), { method: 'DELETE' });
      say(r.ok ? null : r); if (r.ok) toast(t('tab.files.sh_dev_revoked')); load();
    } else if (act === 'dev-new') openDevice(opts.spaces || [], load);
  });
  const scopeOf = space => (opts.spaces || []).find(s => s.name === space)?.scope || '';
  load();
  return { destroy() { S.dead = true; }, reload: load };
}

// ---- a new device ---------------------------------------------------------------------------------------------------------

function openDevice(spaces, onDone) {
  const scopes = L.deviceScopes(spaces);
  const dlg = document.createElement('dialog');
  dlg.className = 'ef-dlg';
  dlg.setAttribute('aria-labelledby', 'ef-dv-title');
  const optionsHtml = scopes.map(s => `<option value="${escHtml(s)}">${escHtml(s)}</option>`).join('');
  dlg.innerHTML = `<form class="ef-lk" id="ef-dv-form"><h2 id="ef-dv-title">${escHtml(t('tab.files.sh_dev_new'))}</h2>
    <p class="ef-note">${escHtml(t('tab.files.sh_dev_new_note'))}</p>
    <label for="ef-dv-name">${escHtml(t('tab.files.sh_dev_name'))}</label>
    <input type="text" id="ef-dv-name" maxlength="${Number(L.MAX_DEVICE_NAME)}" autocomplete="off">
    <label for="ef-dv-scope">${escHtml(t('tab.files.sh_dev_scope'))}</label>
    <select id="ef-dv-scope">${optionsHtml}</select>
    <label class="ef-chk"><input type="checkbox" id="ef-dv-ro"> ${escHtml(t('tab.files.sh_dev_readonly_ask'))}</label>
    <p class="ef-err" id="ef-dv-err" role="alert" hidden></p>
    <div class="ef-dlg-act"><button type="submit" id="ef-dv-go">${escHtml(t('tab.files.sh_dev_make'))}</button><button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div></form>
    <div id="ef-dv-ready" hidden></div>`;
  document.body.appendChild(dlg);
  const $ = id => dlg.querySelector(`#${id}`);
  const close = () => { try { dlg.close(); } catch { /* already closed */ } dlg.remove(); };   // the token leaves the page with the dialog
  dlg.addEventListener('click', e => { if (e.target.closest('[data-close]')) close(); });
  dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
  $('ef-dv-form').addEventListener('submit', async e => {
    e.preventDefault();
    const err = key => { $('ef-dv-err').hidden = !key; $('ef-dv-err').textContent = key ? t(key) : ''; };
    if (!L.deviceNameOk($('ef-dv-name').value)) return err('tab.files.sh_dev_bad_name');
    if (!scopes.length) return err('tab.files.sh_dev_no_scope');
    err(null); $('ef-dv-go').disabled = true;
    const r = await call(L.DEVICES_URL, { method: 'POST', body: JSON.stringify(L.deviceBody($('ef-dv-name').value, $('ef-dv-scope').value, $('ef-dv-ro').checked)) });
    $('ef-dv-go').disabled = false;
    if (!r.ok) return err(r.status === 403 ? 'tab.files.sh_dev_err_stepup' : L.errorKey(r.status, r.code));
    const token = typeof r.body?.token === 'string' ? r.body.token : '';
    $('ef-dv-form').hidden = true;
    const ready = $('ef-dv-ready'); ready.hidden = false;
    ready.innerHTML = `<h2>${escHtml(t('tab.files.sh_dev_ready'))}</h2><p class="ef-note">${escHtml(t('tab.files.sh_dev_once'))}</p>
      <p><code class="ef-code">${escHtml(token)}</code></p>
      <div class="ef-dlg-act"><button type="button" data-copy>${escHtml(t('tab.files.sh_copy'))}</button><button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div>`;
    ready.querySelector('[data-copy]').onclick = () => copy(token);
    onDone();
  });
  dlg.showModal();
  $('ef-dv-name').focus();
}

// ---- who has this space / folder ------------------------------------------------------------------------------------------

/**
 * The people dialog for a target `{ id, name, kind }` of `space`: `id` empty and kind 'space' is the whole space. Lists who has it
 * (and, for a folder, who has it through a parent), changes a role, removes a person, and adds one: an offer (the person answers) or,
 * for a group that cannot answer, a direct grant.
 */
export function openPeople(space, target, opts = {}) {
  const kind = target.id ? target.kind || 'folder' : 'space';
  const item = target.id || '';
  const dlg = document.createElement('dialog');
  dlg.className = 'ef-dlg';
  dlg.setAttribute('aria-labelledby', 'ef-pp-title');
  const roleOptionsHtml = L.rolesFor(kind).map(r => `<option value="${escHtml(r)}">${escHtml(roleName(r))}</option>`).join('');
  dlg.innerHTML = `<div class="ef-lk"><h2 id="ef-pp-title">${escHtml(t('tab.files.sh_people_title', { name: target.name }))}</h2>
    ${kind === 'file' ? `<p class="ef-note">${escHtml(t('tab.files.sh_file_note'))}</p>` : ''}
    <p class="ef-err" id="ef-pp-err" role="alert" hidden></p>
    <div id="ef-pp-list" aria-live="polite"></div>
    <form id="ef-pp-form" class="ef-pp-form"><h3>${escHtml(t('tab.files.sh_add'))}</h3>
      <label for="ef-pp-who">${escHtml(t('tab.files.sh_person'))}</label>
      <input type="text" id="ef-pp-who" autocomplete="off" spellcheck="false" autocapitalize="none">
      <label for="ef-pp-role">${escHtml(t('tab.files.sh_role'))}</label>
      <select id="ef-pp-role">${roleOptionsHtml}</select>
      <p class="ef-note">${escHtml(t('tab.files.sh_offer_note'))}</p>
      <div class="ef-acts"><button type="submit" id="ef-pp-offer">${escHtml(t('tab.files.sh_offer'))}</button>
        <button type="button" id="ef-pp-grant">${escHtml(t('tab.files.sh_grant_now'))}</button></div></form>
    <div class="ef-dlg-act"><button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div></div>`;
  document.body.appendChild(dlg);
  const $ = id => dlg.querySelector(`#${id}`);
  let dirty = false, dead = false;
  const say = key => { $('ef-pp-err').hidden = !key; $('ef-pp-err').textContent = key ? (typeof key === 'string' ? t(key) : errText(key)) : ''; };
  const close = () => { dead = true; try { dlg.close(); } catch { /* already closed */ } dlg.remove(); if (dirty && opts.onDone) opts.onDone(); };
  dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });

  async function load() {
    const r = await call(L.membersUrl(space, item));
    if (dead) return;
    if (!r.ok) { $('ef-pp-list').innerHTML = `<div class="ef-empty">${escHtml(t(r.status === 404 ? 'tab.files.sh_folders_off' : L.errorKey(r.status, r.code)))}</div>`; return; }
    const m = L.readMembers(r.body);
    const rowsHtml = m.direct.map(x => {
      const optionsHtml = L.rolesFor(kind).map(role => `<option value="${escHtml(role)}"${role === x.role ? ' selected' : ''}>${escHtml(roleName(role))}</option>`).join('');
      return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(x.member)}</span>
        <label><span class="visually-hidden">${escHtml(t('tab.files.sh_role'))}</span>
        <select data-member="${escHtml(x.member)}" aria-label="${escHtml(t('tab.files.sh_role_of', { person: x.member }))}">${optionsHtml}</select></label>
        <button type="button" data-remove="${escHtml(x.member)}">${escHtml(t('tab.files.sh_remove'))}</button></div></li>`;
    }).join('');
    const inheritedHtml = m.inherited.map(x => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(x.member)}</span>${chips(roleName(x.role))}
        <span class="ef-meta">${escHtml(x.fromSpace ? t('tab.files.sh_inherited_space') : t('tab.files.sh_inherited_from', { name: x.from }))}</span></div></li>`).join('');
    const directHtml = m.direct.length ? `<ul class="ef-list">${rowsHtml}</ul>` : `<div class="ef-empty">${escHtml(t('tab.files.sh_people_none'))}</div>`;
    const inheritedBlockHtml = m.inherited.length ? `<h3>${escHtml(t('tab.files.sh_inherited'))}</h3><p class="ef-note">${escHtml(t('tab.files.sh_inherited_note'))}</p><ul class="ef-list">${inheritedHtml}</ul>` : '';
    $('ef-pp-list').innerHTML = `${directHtml}${inheritedBlockHtml}`;
  }

  const form = () => L.checkShare($('ef-pp-who').value, $('ef-pp-role').value, kind, opts.ownScope);
  $('ef-pp-form').addEventListener('submit', async e => {
    e.preventDefault();
    const c = form();
    if (c.error) return say(`tab.files.sh_bad_${c.error}`);
    say(null); $('ef-pp-offer').disabled = true;
    const r = await call(L.offerCreateUrl(space), { method: 'POST', body: JSON.stringify(L.offerBody(c.member, c.role, item)) });
    $('ef-pp-offer').disabled = false;
    if (!r.ok) return say(r);
    dirty = true; $('ef-pp-who').value = ''; toast(t('tab.files.sh_offered')); load();
  });
  $('ef-pp-grant').addEventListener('click', async () => {
    const c = form();
    if (c.error) return say(`tab.files.sh_bad_${c.error}`);
    say(null);
    const r = await call(L.memberUrl(space, item, c.member), { method: 'PUT', body: JSON.stringify({ role: c.role }) });
    if (!r.ok) return say(r);
    dirty = true; $('ef-pp-who').value = ''; toast(t('tab.files.sh_granted')); load();
  });
  dlg.addEventListener('click', async e => {
    if (e.target.closest('[data-close]')) return close();
    const rm = e.target.closest('button[data-remove]');
    if (rm) {
      rm.disabled = true;
      const r = await call(L.memberUrl(space, item, rm.dataset.remove), { method: 'DELETE' });
      if (!r.ok) { rm.disabled = false; return say(r); }
      dirty = true; say(null); toast(t('tab.files.sh_removed')); load();
    }
  });
  dlg.addEventListener('change', async e => {
    const sel = e.target.closest('select[data-member]');
    if (!sel) return;
    const r = await call(L.memberUrl(space, item, sel.dataset.member), { method: 'PUT', body: JSON.stringify({ role: sel.value }) });
    if (!r.ok) say(r); else { say(null); dirty = true; toast(t('tab.files.sh_role_saved')); }
    load();
  });
  dlg.showModal();
  load();
  $('ef-pp-who').focus();
  return { close };
}
