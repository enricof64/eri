// SPDX-License-Identifier: MPL-2.0
/**
 * The wiki "Share" sheet (SPEC 1001.8): one sentence first, who sees it, one action at a time, the result shown BEFORE it is
 * applied, a plain "Done", and "Undo" for 30 seconds. Native <dialog>. Every interpolation goes through escHtml; every string
 * through t().
 */
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { api, WikiError } from './host.js';
import * as S from './share-model.js';

export const shareApi = {
  view: api.shareView, preview: api.sharePreview, grant: api.shareGrant, revoke: api.shareRevoke,
};

const say = (s) => { const o = S.sentenceOf(s, (a) => a.join(', ')); return o.key ? t(o.key, o.params) : ''; };

/** Open the sheet for a wiki `{space, slug, title}`. Resolves when it closes. */
export function openShare(wiki, svc = shareApi) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'nw-dialog nw-share';
    dlg.setAttribute('aria-labelledby', 'nw-sh-title');
    document.body.appendChild(dlg);
    const st = { view: null, pending: null, done: '', undo: null, timer: null, err: '', busy: false };
    const close = () => { clearTimeout(st.timer); try { dlg.close(); } catch { /* already closed */ } dlg.remove(); resolve(); };
    const fail = (e) => { st.err = t(S.errorKey(e instanceof WikiError ? e.code : '')); st.busy = false; draw(); };

    function draw() {
      const v = st.view;
      const m = S.mode(v);
      const sentence = v ? say(v.sentence) : t('nwiki.loading');
      const people = v ? v.people.map(S.rowOf) : [];
      const listHtml = people.length ? `<ul class="nw-share-list">${people.map(p => `<li><span class="nw-share-who">${escHtml(p.member)}</span>
          <span>${escHtml(t(p.roleKey))}</span>${p.viaKey ? `<span class="nw-share-tag">${escHtml(t(p.viaKey, { name: p.viaName }))}</span>` : ''}
          ${m === 'manage' && p.removable ? `<button type="button" class="btn" data-act="remove" data-member="${escHtml(p.member)}">${escHtml(t('nwiki.share_stop'))}</button>` : ''}</li>`).join('')}</ul>` : '';
      const noteHtml = m === 'project' ? `<p class="nw-share-note">${escHtml(t('nwiki.share_managed'))}</p>` : '';
      let actionHtml = '';
      if (st.pending) {
        actionHtml = `<div class="nw-share-step" role="status"><p>${escHtml(say(st.pending.sentence))}</p>
          <div class="nw-dlg-actions"><button type="button" class="btn" data-act="back">${escHtml(t('common.cancel'))}</button>
          <button type="button" class="btn btn--primary" data-act="apply" ${st.busy ? 'disabled' : ''}>${escHtml(t('nwiki.share_apply'))}</button></div></div>`;
      } else if (m === 'manage') {
        actionHtml = `<form class="nw-share-add" data-act="add"><label>${escHtml(t('nwiki.share_member_label'))}
            <input class="nw-dlg-input" name="member" maxlength="31" autocomplete="off" autocapitalize="none" spellcheck="false" required></label>
          <label>${escHtml(t('nwiki.share_role_label'))}<select name="role"><option value="read">${escHtml(t('nwiki.share_role_read'))}</option>
            <option value="write">${escHtml(t('nwiki.share_role_write'))}</option></select></label>
          <button class="btn btn--primary">${escHtml(t('nwiki.share_next'))}</button></form>`;
      }
      const doneHtml = st.done ? `<p class="nw-share-done" role="status">${escHtml(st.done)}${st.undo ? ` <button type="button" class="btn" data-act="undo">${escHtml(t('nwiki.share_undo'))}</button>` : ''}</p>` : '';
      dlg.innerHTML = `<div class="nw-dlg-form"><h2 class="nw-dlg-title" id="nw-sh-title">${escHtml(t('nwiki.share_title', { title: wiki.title || wiki.slug }))}</h2>
        <p class="nw-share-sentence">${escHtml(sentence)}</p>${listHtml}${noteHtml}${actionHtml}${doneHtml}
        ${st.err ? `<p class="nw-share-err" role="alert">${escHtml(st.err)}</p>` : ''}
        <div class="nw-dlg-actions"><button type="button" class="btn" data-act="close">${escHtml(t('nwiki.share_close'))}</button></div></div>`;
    }

    async function load() { try { st.view = await svc.view(wiki.space, wiki.slug); st.err = ''; } catch (e) { return fail(e); } draw(); }

    function setUndo(inv) {
      clearTimeout(st.timer);
      st.undo = inv;
      st.timer = setTimeout(() => { st.undo = null; draw(); }, S.UNDO_MS);
    }

    dlg.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
    dlg.addEventListener('submit', async (e) => {
      const f = e.target.closest('form[data-act="add"]');
      if (!f) return;
      e.preventDefault();
      const member = String(new FormData(f).get('member') || '').trim().toLowerCase();
      const role = String(new FormData(f).get('role') || 'read');
      if (!S.validMember(member)) { st.err = t('nwiki.share_err_bad_member'); draw(); return; }
      try { st.pending = { action: 'add', member, role, sentence: await svc.preview(wiki.space, wiki.slug, { action: 'add', member, role }) }; st.err = ''; } catch (x) { return fail(x); }
      draw();
    });
    dlg.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-act]');
      if (!b || b.tagName === 'FORM') return;
      const act = b.dataset.act;
      if (act === 'close') return close();
      if (act === 'back') { st.pending = null; return draw(); }
      if (act === 'remove') {
        const member = b.dataset.member;
        try { st.pending = { action: 'remove', member, previous: (st.view.people.find(p => p.member === member) || {}).role, sentence: await svc.preview(wiki.space, wiki.slug, { action: 'remove', member }) }; st.err = ''; } catch (x) { return fail(x); }
        return draw();
      }
      if (act === 'apply' && st.pending && !st.busy) {
        const p = st.pending; st.busy = true; draw();
        const previous = p.action === 'add' ? (st.view.people.find(x => x.member === p.member && x.via === 'direct') || {}).role : p.previous;
        try {
          st.view = p.action === 'add' ? await svc.grant(wiki.space, wiki.slug, p.member, p.role) : await svc.revoke(wiki.space, wiki.slug, p.member);
        } catch (x) { st.pending = null; return fail(x); }
        st.pending = null; st.busy = false; st.err = '';
        st.done = t(S.doneKey(p.action, p.role), { member: p.member });
        setUndo(S.inverse(p.action, p.member, p.role, previous));
        return draw();
      }
      if (act === 'undo' && st.undo) {
        const inv = st.undo; st.undo = null; clearTimeout(st.timer);
        try { st.view = inv.action === 'add' ? await svc.grant(wiki.space, wiki.slug, inv.member, inv.role) : await svc.revoke(wiki.space, wiki.slug, inv.member); st.done = ''; toast(t('nwiki.share_undone')); } catch (x) { return fail(x); }
        draw();
      }
    });
    draw();
    dlg.showModal();
    load();
  });
}
