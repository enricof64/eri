// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Server" section (F4, spec 992): a READ-ONLY view of the server's shares and disks, served by a
 * separate helper that only the owner can use. Two secrets unlock it: the owner token and a 6-digit code; both stay in
 * memory (never in storage, never in the URL) and the session ends with the tab. Nothing here writes, renames,
 * downloads in bulk or builds an index: names and sizes are shown as they come and forgotten with the page.
 *
 * Every interpolation goes through escHtml; labels through t(). File names are content: never t(), always escHtml.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';

export function mountServer(host) {
  const S = { token: '', session: '', view: 'shares', root: '', path: '', share: '', sharePath: '', items: [], next: null, busy: false, dead: false, ctl: new AbortController(), roots: [], jobIds: new Set() };

  const hdr = () => ({ Authorization: `Bearer ${S.token}`, 'X-Ro-Session': S.session });
  async function ro(tail, params, opts = {}) {
    const r = await fetch(M.roUrl(tail, params), { ...opts, headers: { ...hdr(), ...(opts.headers || {}) }, signal: S.ctl.signal });
    if (r.status === 401) { lock(); throw Object.assign(new Error('locked'), { status: 401 }); }
    return r;
  }
  async function roJson(tail, params, opts) {
    const r = await ro(tail, params, opts);
    let j = null;
    try { j = await r.json(); } catch { /* not JSON */ }
    if (!r.ok) { const e = new Error(j?.error?.message || `HTTP ${r.status}`); e.status = r.status; e.code = j?.error?.code; throw e; }
    return j;
  }

  // A size walk reads the disk: it must not outlive what asked for it. Leaving a folder, locking, closing the tab or the
  // page all cancel it (the helper also stops it at its own caps).
  function cancelJobs() {
    for (const id of S.jobIds) {
      try { fetch(M.roUrl(`size/${encodeURIComponent(id)}`), { method: 'DELETE', headers: hdr(), keepalive: true }).catch(() => {}); } catch { /* the helper's own caps still apply */ }
    }
    S.jobIds.clear();
  }
  const onHide = () => cancelJobs();
  window.addEventListener('pagehide', onHide);

  function lock() { cancelJobs(); S.token = ''; S.session = ''; S.items = []; if (!S.dead) drawLogin(); }

  // ---- unlock ----
  function drawLogin(msg = '') {
    host.innerHTML = `<div class="ef-srv">
      <p class="ef-note">${escHtml(t('tab.files.srv_intro'))}</p>
      <form class="ef-srv-login" id="ef-srv-form" autocomplete="off">
        <label>${escHtml(t('tab.files.srv_token'))}<input id="ef-srv-token" type="password" autocomplete="off" required></label>
        <label>${escHtml(t('tab.files.srv_code'))}<input id="ef-srv-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code" required></label>
        <button type="submit">${escHtml(t('tab.files.srv_unlock'))}</button>
      </form>
      <div class="ef-empty" id="ef-srv-msg" role="alert">${escHtml(msg)}</div></div>`;
    host.querySelector('#ef-srv-form').onsubmit = async e => {
      e.preventDefault();
      const tok = host.querySelector('#ef-srv-token').value.trim(), code = host.querySelector('#ef-srv-code').value.trim();
      try {
        const r = await fetch(`${M.HOSTRO}/v1/ro/session`, { method: 'POST', headers: { Authorization: `Bearer ${tok}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ code }), signal: S.ctl.signal });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) { drawLogin(t(r.status === 429 ? 'tab.files.srv_locked' : r.status === 403 ? 'tab.files.srv_network' : 'tab.files.srv_wrong')); return; }
        S.token = tok; S.session = j.session;
        host.querySelector('#ef-srv-token').value = '';
        await start();
      } catch (x) { if (x.name !== 'AbortError') drawLogin(t('tab.files.unavailable')); }
    };
  }

  // ---- the view ----
  function rootBadgeHtml(r) {
    const spinHtml = r.spundown === true ? `<span class="ef-chip" data-status="review">${escHtml(t('tab.files.srv_asleep'))}</span>`
      : (r.state_known === false ? `<span class="ef-chip" data-status="review">${escHtml(t('tab.files.srv_spin_unknown'))}</span>` : '');
    return `<span class="ef-chip">${escHtml(r.label || r.name)} · ${escHtml(t(`tab.files.srv_kind_${r.kind}`, null, r.kind))}</span>${spinHtml}`;
  }

  function shell() {
    const rootsHtml = S.roots.map(rootBadgeHtml).join(' ');
    const viewsHtml = ['shares', 'disks'].map(v => `<button type="button" data-v="${escHtml(v)}" aria-pressed="${S.view === v}">${escHtml(t(`tab.files.srv_${v}`))}</button>`).join('');
    host.innerHTML = `<div class="ef-srv">
      <div class="ef-srv-head"><div class="ef-tabs" id="ef-srv-views">${viewsHtml}</div>
        <span class="ef-srv-roots">${rootsHtml}</span>
        <button type="button" id="ef-srv-audit">${escHtml(t('tab.files.srv_audit'))}</button>
        <button type="button" id="ef-srv-lock">${escHtml(t('tab.files.srv_lock'))}</button></div>
      <p class="ef-note">${escHtml(t('tab.files.srv_ro_note'))}</p>
      <nav class="ef-crumbs" id="ef-srv-crumbs" aria-label="${escHtml(t('tab.files.path'))}"></nav>
      <div id="ef-srv-body" aria-live="polite"></div>
      <div class="ef-pv" id="ef-srv-pv" role="dialog" aria-modal="true" aria-label="${escHtml(t('tab.files.preview'))}" hidden></div></div>`;
    host.querySelector('#ef-srv-views').onclick = e => { const b = e.target.closest('button[data-v]'); if (b) { S.view = b.dataset.v; S.path = ''; S.sharePath = ''; S.share = ''; S.root = ''; shell(); draw(); } };
    host.querySelector('#ef-srv-lock').onclick = async () => { try { await fetch(`${M.HOSTRO}/v1/ro/session`, { method: 'DELETE', headers: hdr() }); } catch { /* the session also expires by itself */ } lock(); };
    host.querySelector('#ef-srv-audit').onclick = showAudit;
  }

  const body = () => host.querySelector('#ef-srv-body');

  function crumbs(parts) {
    const el = host.querySelector('#ef-srv-crumbs');
    if (!el) return;
    el.innerHTML = parts.map((p, i) => `<button type="button" data-i="${escHtml(String(i))}"${i === parts.length - 1 ? ' aria-current="page"' : ''}>${escHtml(p.label)}</button>`).join('<span aria-hidden="true">/</span>');
    el.onclick = e => { const b = e.target.closest('button[data-i]'); if (b) parts[Number(b.dataset.i)].go(); };
  }

  async function draw() {
    if (S.dead) return;
    cancelJobs();
    if (S.view === 'shares') return S.share ? drawShare() : drawShares();
    return S.root ? drawDir() : drawDisks();
  }

  async function guarded(fn) {
    try { return await fn(false); } catch (x) {
      if (x.code === 'spun_down' && confirm(t('tab.files.srv_wake_confirm'))) return fn(true);
      throw x;
    }
  }

  function fail(x) {
    if (x.name === 'AbortError' || x.status === 401) return;
    const key = x.code === 'spun_down' ? 'tab.files.srv_asleep_msg' : x.code === 'denied' ? 'tab.files.srv_denied' : null;
    body().innerHTML = `<div class="ef-empty">${escHtml(key ? t(key) : x.message)}</div>`;
  }

  async function drawShares() {
    crumbs([{ label: t('tab.files.srv_shares'), go: () => {} }]);
    body().innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`;
    try {
      const j = await roJson('shares');
      const rowsHtml = j.shares.map(s => {
        const whereHtml = s.locations.map(l => `<span class="ef-chip">${escHtml(l.root)}</span>`).join(' ');
        const cfgHtml = s.config ? `<span class="ef-meta">${escHtml(t('tab.files.srv_use_cache'))}: ${escHtml(s.config.use_cache || '-')}</span>` : '';
        return `<li class="ef-row"><div class="ef-row-main"><button type="button" class="ef-link" data-share="${escHtml(s.name)}">${escHtml(s.name)}</button> ${whereHtml} ${cfgHtml}</div></li>`;
      }).join('');
      const asleepHtml = j.unknown_roots.length ? `<p class="ef-note">${escHtml(t('tab.files.srv_unknown_roots'))} ${escHtml(j.unknown_roots.join(', '))}</p>` : '';
      body().innerHTML = `${asleepHtml}${rows ? `<ul class="ef-list">${rowsHtml}</ul>` : `<div class="ef-empty">${escHtml(t('tab.files.empty_dir'))}</div>`}`;
      body().onclick = e => { const b = e.target.closest('button[data-share]'); if (b) { S.share = b.dataset.share; S.sharePath = ''; S.items = []; S.next = null; draw(); } };
    } catch (x) { fail(x); }
  }

  async function drawShare(more = false) {
    const parts = [{ label: t('tab.files.srv_shares'), go: () => { S.share = ''; draw(); } }, { label: S.share, go: () => { S.sharePath = ''; S.items = []; S.next = null; draw(); } }];
    let acc = '';
    for (const seg of S.sharePath.split('/').filter(Boolean)) { acc = M.roJoin(acc, seg); const p = acc; parts.push({ label: seg, go: () => { S.sharePath = p; S.items = []; S.next = null; draw(); } }); }
    crumbs(parts);
    if (!more) { S.items = []; S.next = null; body().innerHTML = `<p class="ef-note">${escHtml(t('tab.files.srv_merge_warn'))}</p><div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`; }
    try {
      const j = await guarded(wake => roJson('share/list', { share: S.share, path: S.sharePath, after: more ? S.next : '', limit: 200, wake }));
      S.items = S.items.concat(j.entries); S.next = j.next;
      const rowsHtml = S.items.map(e => {
        const locsHtml = e.locations.map(l => `<span class="ef-chip">${escHtml(l.root)}${l.size != null ? ` · ${escHtml(M.fmtSize(l.size))}` : ''}</span>`).join(' ');
        const dupHtml = e.duplicate ? `<span class="ef-chip" data-status="duplicate">${escHtml(t('tab.files.srv_duplicate'))}</span>` : '';
        const nameHtml = e.type === 'dir' ? `<button type="button" class="ef-link" data-dir="${escHtml(e.name)}">${escHtml(e.name)}</button>` : `<span class="ef-name">${escHtml(e.name)}</span>`;
        return `<li class="ef-row"><div class="ef-row-main">${nameHtml} ${locsHtml} ${dupHtml}</div></li>`;
      }).join('');
      const skippedHtml = j.locations_skipped.length ? `<p class="ef-note">${escHtml(t('tab.files.srv_skipped'))} ${escHtml(j.locations_skipped.join(', '))}</p>` : '';
      const moreHtml = S.next ? `<button type="button" id="ef-srv-more">${escHtml(t('tab.files.srv_more'))}</button>` : '';
      body().innerHTML = `${skippedHtml}${rows ? `<ul class="ef-list">${rowsHtml}</ul>` : `<div class="ef-empty">${escHtml(t('tab.files.empty_dir'))}</div>`}${moreHtml}`;
      body().onclick = e => {
        const d = e.target.closest('button[data-dir]');
        if (d) { S.sharePath = M.roJoin(S.sharePath, d.dataset.dir); draw(); }
        if (e.target.closest('#ef-srv-more')) drawShare(true);
      };
    } catch (x) { fail(x); }
  }

  function drawDisks() {
    crumbs([{ label: t('tab.files.srv_disks'), go: () => {} }]);
    const rowsHtml = S.roots.map(r => { const badgeHtml = rootBadgeHtml(r); return `<li class="ef-row"><div class="ef-row-main"><button type="button" class="ef-link" data-root="${escHtml(r.name)}">${escHtml(r.label || r.name)}</button> ${badgeHtml}
      <span class="ef-meta">${escHtml(t('tab.files.srv_default_policy'))}: ${escHtml(t(`tab.files.srv_policy_${r.default_policy}`, null, r.default_policy))}</span></div></li>`; }).join('');
    body().innerHTML = `<ul class="ef-list">${rowsHtml}</ul>`;
    body().onclick = e => { const b = e.target.closest('button[data-root]'); if (b) { S.root = b.dataset.root; S.path = ''; S.items = []; S.next = null; draw(); } };
  }

  async function drawDir(more = false) {
    const parts = [{ label: t('tab.files.srv_disks'), go: () => { S.root = ''; draw(); } }, { label: S.root, go: () => { S.path = ''; draw(); } }];
    let acc = '';
    for (const seg of S.path.split('/').filter(Boolean)) { acc = M.roJoin(acc, seg); const p = acc; parts.push({ label: seg, go: () => { S.path = p; draw(); } }); }
    crumbs(parts);
    if (!more) { S.items = []; S.next = null; body().innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`; }
    try {
      const j = await guarded(wake => roJson('list', { root: S.root, path: S.path, after: more ? S.next : '', limit: 200, wake }));
      S.items = S.items.concat(j.entries); S.next = j.next;
      const truncHtml = j.truncated ? `<p class="ef-note">${escHtml(t('tab.files.srv_truncated'))}</p>` : '';
      const rowsHtml = S.items.map((e, i) => {
        const isDir = e.type === 'dir';
        const nameHtml = isDir ? `<button type="button" class="ef-link" data-dir="${escHtml(e.name)}">${escHtml(e.name)}/</button>` : `<span class="ef-name">${escHtml(e.name)}</span>`;
        const sizeHtml = e.size != null ? escHtml(M.fmtSize(e.size)) : '';
        const policyHtml = `<span class="ef-chip">${escHtml(t(`tab.files.srv_policy_${e.policy}`, null, e.policy))}</span>`;
        const kindHtml = ['mount', 'symlink', 'fifo', 'socket', 'chardev', 'blockdev'].includes(e.type) ? `<span class="ef-chip">${escHtml(t(`tab.files.srv_type_${e.type}`, null, e.type))}</span>` : '';
        const errHtml = e.error === 'denied' ? `<span class="ef-chip" data-status="failed">${escHtml(t('tab.files.srv_denied_short'))}</span>` : '';
        const actsHtml = (isDir ? `<button type="button" data-size="${escHtml(String(i))}">${escHtml(t('tab.files.srv_size'))}</button>` : '')
          + (e.readable ? `<button type="button" data-view="${escHtml(String(i))}">${escHtml(t('tab.files.preview'))}</button>` : '');
        return `<li class="ef-row"><div class="ef-row-main">${nameHtml} ${kindHtml} ${policyHtml} ${errHtml} <span class="ef-meta">${sizeHtml}</span> <span class="ef-meta" id="ef-srv-size-${escHtml(String(i))}"></span> ${actsHtml}</div></li>`;
      }).join('');
      const moreHtml = S.next ? `<button type="button" id="ef-srv-more">${escHtml(t('tab.files.srv_more'))}</button>` : '';
      body().innerHTML = `${truncHtml}${rows ? `<ul class="ef-list">${rowsHtml}</ul>` : `<div class="ef-empty">${escHtml(t('tab.files.empty_dir'))}</div>`}${moreHtml}`;
      body().onclick = e => {
        const d = e.target.closest('button[data-dir]');
        if (d) { S.path = M.roJoin(S.path, d.dataset.dir); draw(); return; }
        const sz = e.target.closest('button[data-size]');
        if (sz) return startSize(Number(sz.dataset.size));
        const v = e.target.closest('button[data-view]');
        if (v) return preview(S.items[Number(v.dataset.view)]);
        if (e.target.closest('#ef-srv-more')) drawDir(true);
      };
    } catch (x) { fail(x); }
  }

  // ---- sizes: asked for one folder at a time, polled, cancellable by leaving ----
  async function startSize(i) {
    const e = S.items[i], cell = host.querySelector(`#ef-srv-size-${i}`);
    if (!e || !cell) return;
    cell.textContent = t('tab.files.srv_sizing');
    try {
      const j = await guarded(wake => roJson('size', { root: S.root, path: M.roJoin(S.path, e.name), wake }, { method: 'POST' }));
      S.jobIds.add(j.job);
      for (let n = 0; n < 1200 && !S.dead && S.jobIds.has(j.job); n++) {
        await new Promise(r => setTimeout(r, n < 10 ? 300 : 1000));
        const s = await roJson(`size/${encodeURIComponent(j.job)}`);
        const live = host.querySelector(`#ef-srv-size-${i}`);
        if (!live) return;
        if (s.state !== 'running') { S.jobIds.delete(j.job); live.textContent = `${M.fmtSize(s.bytes)} · ${s.files} ${t('tab.files.srv_files')}${s.state === 'partial' ? ` · ${t('tab.files.srv_partial')}` : ''}`; return; }
        live.textContent = `${M.fmtSize(s.bytes)}… (${s.entries})`;
      }
    } catch (x) { cell.textContent = x.code === 'busy' ? t('tab.files.srv_busy') : (x.status === 401 ? '' : x.message); }
  }

  // ---- preview: only where the policy allows content; the helper sets the type, the page only displays it ----
  const pv = () => host.querySelector('#ef-srv-pv');
  function closePreview() { const p = pv(); if (p) { p.hidden = true; p.innerHTML = ''; } if (S.blob) { URL.revokeObjectURL(S.blob); S.blob = null; } }
  async function preview(e) {
    if (!e) return;
    const p = pv();
    p.hidden = false;
    p.innerHTML = `<div class="ef-pv-head"><span class="ef-name">${escHtml(e.name)}</span><button type="button" id="ef-srv-pv-x">${escHtml(t('tab.files.close'))}</button></div><div class="ef-pv-body">${escHtml(t('tab.files.loading'))}</div>`;
    p.querySelector('#ef-srv-pv-x').onclick = closePreview;
    const bodyEl = p.querySelector('.ef-pv-body');
    try {
      const r = await guarded(async wake => {
        const resp = await ro('read', { root: S.root, path: M.roJoin(S.path, e.name), max: 262144, wake });
        if (!resp.ok) { const j = await resp.json().catch(() => ({})); throw Object.assign(new Error(j?.error?.message || `HTTP ${resp.status}`), { code: j?.error?.code, status: resp.status }); }
        return resp;
      });
      const pvKind = M.roPreviewKind(r.headers.get('content-type'));
      if (kind === 'image') { S.blob = URL.createObjectURL(await r.blob()); bodyEl.innerHTML = `<img class="ef-pv-img" alt="" src="${escHtml(S.blob)}">`; }
      else if (kind === 'text') { const pre = document.createElement('pre'); pre.textContent = await r.text(); bodyEl.replaceChildren(pre); if (r.headers.get('x-ro-truncated')) { const n = document.createElement('p'); n.className = 'ef-note'; n.textContent = t('tab.files.preview_cut', { kb: 256 }); bodyEl.append(n); } }
      else bodyEl.textContent = t('tab.files.preview_none');
    } catch (x) { bodyEl.textContent = x.code === 'not_content' ? t('tab.files.srv_not_content') : x.message; }
  }

  async function showAudit() {
    try {
      const j = await roJson('audit', { limit: 40 });
      const rowsHtml = j.lines.slice().reverse().map(l => `<li class="ef-row"><span class="ef-meta">${escHtml(new Date(l.ts * 1000).toISOString().slice(0, 19))}</span> <span class="ef-chip">${escHtml(l.action)}</span> <span class="ef-chip" data-status="${escHtml(l.result === 'ok' ? 'done' : 'failed')}">${escHtml(l.result)}</span> <span class="ef-path">${escHtml(`${l.root}/${l.path}`)}</span></li>`).join('');
      const p = pv();
      p.hidden = false;
      p.innerHTML = `<div class="ef-pv-head"><span class="ef-name">${escHtml(t('tab.files.srv_audit'))}</span><button type="button" id="ef-srv-pv-x">${escHtml(t('tab.files.close'))}</button></div><div class="ef-pv-body"><ul class="ef-list">${rowsHtml}</ul></div>`;
      p.querySelector('#ef-srv-pv-x').onclick = closePreview;
    } catch (x) { if (x.status !== 401) toast(x.message); }
  }

  async function start() {
    try {
      S.roots = (await roJson('roots')).roots;
      shell();
      draw();
    } catch (x) { if (x.status !== 401) drawLogin(x.message); }
  }

  drawLogin();
  return {
    destroy() {
      cancelJobs();
      window.removeEventListener('pagehide', onHide);
      S.dead = true; S.ctl.abort(); closePreview();
      S.token = ''; S.session = '';
      host.innerHTML = '';
    },
  };
}
