// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, folder links and favourites (SPEC 1012). Used by the Browse section:
 *   - the favourites bar (shortcuts to folders, never copies),
 *   - inside a folder of a Projects space: the linked folders above the files, "Link a folder" and "Remove link",
 *   - the "Link a folder" picker, with a confirmation before a folder that is shared with you, not yours.
 * The server decides everything (who may open a link, what is allowed); this file asks, shows the answer and says why it failed.
 * Every interpolation goes through escHtml; labels through t(). Every control is a real button: Tab, Enter, Space and Escape work.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';
import * as L from './links-model.js';

/** One call to a Files route. Resolves `{ ok, status, body, code }`; a network failure is status 0, never a throw. */
async function call(url, opts = {}) {
  try {
    const r = await fetch(url, { ...opts, headers: opts.body ? { 'Content-Type': 'application/json' } : {} });
    const body = r.status === 204 ? null : await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}

/** Whether folder links are on (`GET /favourites` is 404 while the server's switch is off). */
export async function probe() { return (await call(L.FAVOURITES_URL)).ok; }

/**
 * `host` holds `#ef-fav` and `#ef-links` (drawn by Browse). `ctx`: `space` (the page's space object), `cur()` (the open folder
 * `{id, name}`, id empty at the space root), `spaces`, `open(spaceName, folder, from)` (go to a real folder; `from` is the project folder to come back to, or null), `back` (where a link was
 * opened from, or null) and `onBack()`.
 */
export function mountLinks(host, ctx) {
  const fav = host.querySelector('#ef-fav'), strip = host.querySelector('#ef-links');
  const S = { favs: [], links: [], writable: false, dead: false, gate: 0 };

  // ---- favourites ----------------------------------------------------------------------------------------------------------
  async function loadFavs() {
    const r = await call(L.FAVOURITES_URL);
    if (S.dead) return;
    S.favs = r.ok ? L.readFavourites(r.body) : [];
    drawFavs();
  }
  function drawFavs() {
    const here = ctx.cur();
    const mine = here.id ? L.favouriteFor(S.favs, ctx.space.name, here.id) : null;
    const chipsHtml = S.favs.map(f => {
      const name = f.label || f.target?.name || '';
      const openHtml = f.state === 'ok'
        ? `<button type="button" class="ef-fav-open" data-open="${escHtml(String(f.id))}" aria-label="${escHtml(t('tab.files.fav_open', { name }))}" title="${escHtml(L.placeOf(f.target))}">${escHtml(name)}</button>`
        : `<span class="ef-fav-open ef-gone" aria-disabled="true" title="${escHtml(t('tab.files.ln_unavailable_why'))}">${escHtml(t('tab.files.fav_unavailable', { name }))}</span>`;
      return `<span class="ef-fav-chip">${openHtml}<button type="button" class="ef-fav-x" data-del="${escHtml(String(f.id))}" aria-label="${escHtml(`${t('tab.files.fav_remove')}: ${name}`)}" title="${escHtml(t('tab.files.fav_remove'))}">×</button></span>`;
    }).join('');
    fav.innerHTML = `<span class="ef-fav-title">${escHtml(t('tab.files.fav_title'))}</span>
      ${chipsHtml || `<span class="ef-meta">${escHtml(t('tab.files.fav_none'))}</span>`}
      <button type="button" class="ef-fav-toggle" data-star aria-pressed="${escHtml(String(!!mine))}">${escHtml(t(mine ? 'tab.files.fav_remove' : 'tab.files.fav_add'))}</button>`;
  }
  fav.addEventListener('click', async e => {
    const o = e.target.closest('button[data-open]');
    if (o) {
      const f = S.favs.find(x => String(x.id) === o.dataset.open);
      if (f?.target) ctx.open(f.target.space, { id: f.target.id, name: f.target.name }, null);
      return;
    }
    const d = e.target.closest('button[data-del]');
    if (d) { d.disabled = true; await removeFav(d.dataset.del); return; }
    if (!e.target.closest('button[data-star]')) return;
    const here = ctx.cur();
    if (!here.id) { toast(t('tab.files.fav_pick')); return; }
    const mine = L.favouriteFor(S.favs, ctx.space.name, here.id);
    if (mine) { await removeFav(mine.id); return; }
    const r = await call(L.FAVOURITES_URL, { method: 'PUT', body: JSON.stringify(L.favouriteBody(ctx.space.name, here.id, '')) });
    if (!r.ok) { toast(t(L.errorKey(r.status, r.code))); return; }
    toast(t('tab.files.fav_added'));
    await loadFavs();
  });
  async function removeFav(id) {
    const r = await call(L.favouriteUrl(id), { method: 'DELETE' });
    if (!r.ok && r.status !== 404) { toast(t(L.errorKey(r.status, r.code))); drawFavs(); return; }
    toast(t('tab.files.fav_removed'));
    await loadFavs();
  }

  // ---- the strip of linked folders above the files of a project folder -------------------------------------------------------
  async function refresh() {
    const here = ctx.cur();
    drawFavs();
    const on = L.showsLinks(ctx.space, here.id);
    strip.hidden = !on && !ctx.back;
    if (!on) { S.links = []; S.writable = false; drawStrip(); return; }
    const mine = ++S.gate;
    const r = await call(L.linksUrl(ctx.space.name, here.id));
    if (S.dead || mine !== S.gate) return;   // a newer folder has the floor
    const got = r.ok ? L.readLinks(r.body) : { writable: false, links: [] };
    S.links = got.links; S.writable = got.writable;
    if (!r.ok && r.status !== 404) toast(t(L.errorKey(r.status, r.code)));
    drawStrip();
  }
  function drawStrip() {
    const here = ctx.cur();
    const on = L.showsLinks(ctx.space, here.id);
    const backHtml = ctx.back ? `<button type="button" class="ef-back" data-back title="${escHtml(t('tab.files.ln_back_hint'))}">← ${escHtml(t('tab.files.ln_back'))}</button>
      <span class="ef-meta">${escHtml(t('tab.files.ln_via', { name: ctx.back.name }))}</span>` : '';
    if (!on) { strip.innerHTML = backHtml ? `<div class="ef-back-row">${backHtml}</div>` : ''; return; }
    const rowsHtml = S.links.map(l => {
      const name = l.label || l.target?.name || '';
      const rmHtml = S.writable ? `<button type="button" data-rm="${escHtml(String(l.id))}" title="${escHtml(t('tab.files.ln_remove_hint'))}" aria-label="${escHtml(`${t('tab.files.ln_remove')}: ${name}`)}">${escHtml(t('tab.files.ln_remove'))}</button>` : '';
      if (l.state === 'ok') {
        return `<li class="ef-link"><button type="button" class="ef-link-open" data-go="${escHtml(String(l.id))}" aria-label="${escHtml(`${t('tab.files.ln_open')}: ${name}`)}"><span class="ef-ico" aria-hidden="true">↗</span><span class="ef-name">${escHtml(name)}</span><span class="ef-meta">${escHtml(L.placeOf(l.target))}</span></button>${rmHtml}</li>`;
      }
      return `<li class="ef-link ef-gone"><span class="ef-link-open" aria-disabled="true"><span class="ef-ico" aria-hidden="true">↗</span><span class="ef-name">${escHtml(name)}</span><span class="ef-chip">${escHtml(t('tab.files.ln_unavailable'))}</span><span class="ef-meta">${escHtml(t('tab.files.ln_unavailable_why'))}</span></span>${rmHtml}</li>`;
    }).join('');
    const addHtml = S.writable ? `<button type="button" data-add title="${escHtml(t('tab.files.ln_add_hint'))}">${escHtml(t('tab.files.ln_add'))}</button>` : '';
    strip.innerHTML = `${backHtml ? `<div class="ef-back-row">${backHtml}</div>` : ''}
      <div class="ef-links-head"><strong>${escHtml(t('tab.files.ln_title'))}</strong> ${addHtml}</div>
      ${rowsHtml ? `<ul class="ef-links-list">${rowsHtml}</ul>` : `<p class="ef-meta">${escHtml(t('tab.files.ln_none'))}</p>`}
      <p class="ef-meta">${escHtml(t('tab.files.ln_title_hint'))}</p>`;
  }
  strip.addEventListener('click', async e => {
    if (e.target.closest('[data-back]')) { ctx.onBack?.(); return; }
    const g = e.target.closest('button[data-go]');
    if (g) {
      const l = S.links.find(x => String(x.id) === g.dataset.go);
      if (l?.target) ctx.open(l.target.space, { id: l.target.id, name: l.target.name }, ctx.cur());
      return;
    }
    const rm = e.target.closest('button[data-rm]');
    if (rm) {
      rm.disabled = true;
      const r = await call(L.linkUrl(ctx.space.name, ctx.cur().id, rm.dataset.rm), { method: 'DELETE' });
      if (!r.ok && r.status !== 404) { rm.disabled = false; toast(t(L.errorKey(r.status, r.code))); return; }
      toast(t('tab.files.ln_removed'));
      await refresh();
      strip.querySelector('[data-add]')?.focus();
      return;
    }
    const add = e.target.closest('button[data-add]');
    if (add) openPicker(add);
  });

  // ---- the "Link a folder" picker ----------------------------------------------------------------------------------------------
  function openPicker(opener) {
    const project = ctx.cur();
    const choices = L.linkableSpaces(ctx.spaces);
    const dlg = document.createElement('div');
    dlg.className = 'ef-pv ef-dlg'; dlg.setAttribute('role', 'dialog'); dlg.setAttribute('aria-modal', 'true');
    dlg.setAttribute('aria-label', t('tab.files.ln_pick_title', { name: project.name }));
    host.appendChild(dlg);
    const P = { space: null, stack: [], items: [], busy: false, confirm: null, gate: 0 };
    const close = () => { dlg.remove(); opener?.focus?.(); };

    const body = () => {
      if (P.confirm) {
        dlg.innerHTML = `<div class="ef-pv-head"><span class="ef-name">${escHtml(t('tab.files.ln_confirm_title'))}</span></div>
          <div class="ef-pv-body"><p>${escHtml(t('tab.files.ln_confirm_body', { name: P.confirm.name }))}</p>
          <div class="ef-acts"><button type="button" data-yes>${escHtml(t('tab.files.ln_confirm_yes'))}</button>
          <button type="button" data-no>${escHtml(t('tab.files.ln_confirm_no'))}</button></div></div>`;
        dlg.querySelector('[data-no]').focus();
        return;
      }
      const cur = P.stack[P.stack.length - 1];
      const headHtml = P.space ? `${escHtml(P.space.name)}${P.stack.map(s => ` / ${escHtml(s.name)}`).join('')}` : escHtml(t('tab.files.ln_pick_root'));
      let listHtml;
      if (!P.space) {
        listHtml = choices.length ? choices.map((s, i) => `<li><button type="button" class="ef-pick-row" data-sp="${escHtml(String(i))}"><span class="ef-ico" aria-hidden="true">▸</span><span class="ef-name">${escHtml(s.name)}</span></button></li>`).join('')
          : `<li class="ef-empty">${escHtml(t('tab.files.ln_pick_none'))}</li>`;
      } else {
        listHtml = P.items.length ? P.items.map((it, i) => `<li><button type="button" class="ef-pick-row" data-it="${escHtml(String(i))}" aria-label="${escHtml(`${t('tab.files.ln_pick_open')}: ${it.name}`)}"><span class="ef-ico" aria-hidden="true">▸</span><span class="ef-name">${escHtml(it.name)}</span></button></li>`).join('')
          : `<li class="ef-empty">${escHtml(P.busy ? t('tab.files.loading') : t('tab.files.ln_pick_empty'))}</li>`;
      }
      dlg.innerHTML = `<div class="ef-pv-head"><span class="ef-name">${escHtml(t('tab.files.ln_pick_title', { name: project.name }))}</span>
          <button type="button" data-cancel>${escHtml(t('tab.files.ln_pick_cancel'))}</button></div>
        <div class="ef-pv-body"><p class="ef-meta">${escHtml(t('tab.files.ln_pick_space'))} ${headHtml}</p>
          ${P.space ? `<div class="ef-acts"><button type="button" data-up>${escHtml(t('tab.files.ln_pick_up'))}</button>
            <label class="ef-meta">${escHtml(t('tab.files.ln_pick_label'))} <input type="text" data-label maxlength="${escHtml(String(L.MAX_LABEL))}" value="${escHtml(P.label || '')}"></label>
            ${cur ? `<button type="button" data-here>${escHtml(t('tab.files.ln_pick_here'))}</button>` : ''}</div>` : ''}
          <ul class="ef-links-list">${listHtml}</ul></div>`;
      (dlg.querySelector('.ef-pick-row') || dlg.querySelector('[data-cancel]')).focus();
    };

    async function load() {
      const mine = ++P.gate;
      P.busy = true; P.items = []; body();
      const cur = P.stack[P.stack.length - 1];
      let after = '', pages = 0;
      const items = [];
      do {
        const r = await call(M.treeUrl(P.space.name, cur ? cur.id : '', after, M.PAGE_SIZE));
        if (mine !== P.gate || !dlg.isConnected) return;
        if (!r.ok) { toast(t(L.errorKey(r.status, r.code))); break; }
        items.push(...(Array.isArray(r.body?.items) ? r.body.items : []).filter(x => x?.is_dir && x.id));
        after = r.body?.next || '';
      } while (after && ++pages < 5);
      P.busy = false; P.items = items; body();
    }

    async function add(allowShared) {
      const cur = P.stack[P.stack.length - 1];
      const target = { space: P.space.name, id: cur.id, name: cur.name };
      const r = await call(L.linksUrl(ctx.space.name, project.id), { method: 'POST', body: JSON.stringify(L.addBody(target, P.label, allowShared)) });
      if (L.isSharedTarget(r.status, r.code) && !allowShared) { P.confirm = target; body(); return; }
      if (!r.ok) { P.confirm = null; toast(t(L.errorKey(r.status, r.code))); body(); return; }
      toast(t('tab.files.ln_added'));
      close();
      await refresh();
    }

    dlg.addEventListener('click', e => {
      if (e.target.closest('[data-cancel]')) { close(); return; }
      if (e.target.closest('[data-yes]')) { add(true); return; }
      if (e.target.closest('[data-no]')) { P.confirm = null; body(); return; }
      const sp = e.target.closest('button[data-sp]');
      if (sp) { P.space = choices[+sp.dataset.sp]; P.stack = []; load(); return; }
      const it = e.target.closest('button[data-it]');
      if (it) { const x = P.items[+it.dataset.it]; P.label = dlg.querySelector('[data-label]')?.value || P.label; P.stack.push({ id: x.id, name: x.name }); load(); return; }
      if (e.target.closest('[data-up]')) {
        P.label = dlg.querySelector('[data-label]')?.value || P.label;
        if (P.stack.length) { P.stack.pop(); load(); } else { P.space = null; body(); }
        return;
      }
      if (e.target.closest('[data-here]')) {
        P.label = dlg.querySelector('[data-label]')?.value || '';
        const cur = P.stack[P.stack.length - 1];
        const needs = L.needsConfirm(P.space);
        if (needs && cur) { P.confirm = { space: P.space.name, id: cur.id, name: cur.name }; body(); return; }
        add(false);
      }
    });
    dlg.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); if (P.confirm) { P.confirm = null; body(); } else close(); } });
    body();
  }

  loadFavs().then(refresh);
  return { refresh, destroy() { S.dead = true; strip.innerHTML = ''; fav.innerHTML = ''; host.querySelector('.ef-dlg')?.remove(); } };
}
