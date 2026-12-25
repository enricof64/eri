// SPDX-License-Identifier: MPL-2.0
/**
 * «Share with a link» sheet of the artifact panel: version, expiry, password, [Create link], then the link and the password
 * (shown once), and the links already made for this artifact (copy, revoke). The model is in artifact-share-model.js.
 */
import * as M from './artifact-share-model.js';

/**
 * @param {object} o  {assist, t, escHtml, toast, copyText, modal}
 * @returns {{config: () => Promise<object>, open: (a: {id: string, version: number, title: string, type: string}) => void}}
 */
export function createArtifactShare(o) {
  const { assist, t, escHtml, toast, copyText, modal } = o;
  let cfg = null, cfgAt = 0;

  async function config(force = false) {
    if (!force && cfg && Date.now() - cfgAt < 60000) return cfg;
    try { cfg = await assist(M.configPath()); } catch { cfg = { enabled: false, reason: '' }; }
    cfgAt = Date.now();
    return cfg;
  }

  const plural = (key, n) => t(key, { count: n });

  function open(a) {
    const bk = modal('<div class="art-share"></div>');
    const box = bk.querySelector('.art-share');
    const close = () => bk.remove();
    const state = { busy: false, links: [], error: '', made: null };

    const draw = () => {
      const links = state.links.map(l => M.linkRow(l, Date.now() / 1000));
      const days = plural('tab.chat.artifacts.share_days', M.DEFAULT_DAYS);
      box.innerHTML = '<h2>' + escHtml(t('tab.chat.artifacts.share_title')) + '</h2>'
        + '<p class="ef-note">' + escHtml(a.title || '') + ' · ' + escHtml(t('tab.chat.artifacts.version', { n: a.version })) + '</p>'
        + (state.made ? madeHtml(state.made) : formHtml(days))
        + (links.length ? '<h3>' + escHtml(t('tab.chat.artifacts.share_existing')) + '</h3><ul class="art-share-links">'
          + links.map(linkHtml).join('') + '</ul>' : '')
        + '<p class="ef-err" role="alert"' + (state.error ? '' : ' hidden') + '>' + escHtml(state.error) + '</p>'
        + '<div class="ef-dlg-act"><button type="button" data-close>' + escHtml(t('common.close')) + '</button></div>';
      wire();
    };

    const linkHtml = l => '<li><code>' + escHtml(l.url) + '</code> <span class="ef-note">'
      + escHtml(plural('tab.chat.artifacts.share_days_left', l.days)
        + (l.limit ? ' · ' + t('tab.chat.artifacts.share_downloads', { n: l.downloads ?? 0, max: l.limit }) : '')) + '</span> '
      + '<button type="button" data-copy="' + escHtml(l.url) + '">' + escHtml(t('common.copy')) + '</button> '
      + '<button type="button" data-revoke="' + escHtml(l.id) + '">' + escHtml(t('tab.chat.artifacts.share_revoke')) + '</button></li>';

    const formHtml = days => {
      const top = Math.min(M.MAX_DAYS, Number(cfg?.max_days) || M.MAX_DAYS);
      return '<label for="as-days">' + escHtml(t('tab.chat.artifacts.share_expires')) + ': <output id="as-dv">' + escHtml(days) + '</output></label>'
        + '<input type="range" id="as-days" min="' + M.MIN_DAYS + '" max="' + top + '" step="1" value="' + M.DEFAULT_DAYS + '">'
        + '<label class="ef-chk"><input type="checkbox" id="as-own"> ' + escHtml(t('tab.chat.artifacts.share_password_own')) + '</label>'
        + '<p class="ef-note" id="as-gen">' + escHtml(t('tab.chat.artifacts.share_password_generated')) + '</p>'
        + '<div id="as-pwrow" hidden><label for="as-pw">' + escHtml(t('tab.chat.artifacts.share_password_label')) + '</label>'
        + '<input type="text" id="as-pw" autocomplete="off" spellcheck="false"></div>'
        + '<label for="as-max">' + escHtml(t('tab.chat.artifacts.share_limit')) + '</label>'
        + '<input type="number" id="as-max" min="1" max="' + M.MAX_DOWNLOADS + '" inputmode="numeric">'
        + '<p class="ef-note">' + escHtml(t('tab.chat.artifacts.share_saved_in', { folder: cfg?.folder || '' })) + '</p>'
        + '<div class="ef-dlg-act"><button type="button" data-create' + (state.busy ? ' disabled' : '') + '>'
        + escHtml(t('tab.chat.artifacts.share_create')) + '</button></div>';
    };

    const madeHtml = m => '<h3>' + escHtml(t('tab.chat.artifacts.share_ready')) + '</h3>'
      + '<p><code>' + escHtml(m.share.url) + '</code></p><button type="button" data-copy="' + escHtml(m.share.url) + '">'
      + escHtml(t('tab.chat.artifacts.share_copy_link')) + '</button>'
      + '<p class="ef-note">' + escHtml(t('tab.chat.artifacts.share_password_once')) + '</p>'
      + '<p><code>' + escHtml(m.password) + '</code></p><button type="button" data-copy="' + escHtml(m.password) + '">'
      + escHtml(t('tab.chat.artifacts.share_copy_password')) + '</button>'
      + '<p class="ef-note">' + escHtml(t('tab.chat.artifacts.share_saved_as', { path: (m.saved[0] || {}).path || '' })) + '</p>'
      + (m.extras && m.extras.includes('pdf_unavailable') ? '<p class="ef-note">' + escHtml(t('tab.chat.artifacts.share_no_pdf')) + '</p>' : '');

    function wire() {
      box.onclick = async e => {
        if (e.target.closest('[data-close]')) { close(); return; }
        const c = e.target.closest('[data-copy]');
        if (c) { try { await copyText(c.dataset.copy); } catch { toast(t('tab.chat.artifacts.share_copy_failed')); } return; }
        const r = e.target.closest('[data-revoke]');
        if (r) {
          try { await assist(M.linksPath(a.id, r.dataset.revoke), { method: 'DELETE' }); await reload(); }
          catch (err) { state.error = t(M.errorKey(err.code)); draw(); }
          return;
        }
        if (e.target.closest('[data-create]')) await create();
      };
      const own = box.querySelector('#as-own');
      if (own) {
        const days = box.querySelector('#as-days');
        box.oninput = () => {
          box.querySelector('#as-dv').textContent = plural('tab.chat.artifacts.share_days', Number(days.value));
          box.querySelector('#as-pwrow').hidden = !own.checked;
          box.querySelector('#as-gen').hidden = own.checked;
        };
      }
    }

    async function create() {
      const own = box.querySelector('#as-own').checked;
      const mx = box.querySelector('#as-max').value;
      const req = { version: a.version, days: Number(box.querySelector('#as-days').value), ownPassword: own,
        password: own ? box.querySelector('#as-pw').value : '', maxDownloads: mx ? Number(mx) : null };
      const bad = M.problem(req, cfg || {});
      if (bad) { state.error = t(M.PROBLEM_KEYS[bad]); draw(); return; }
      state.busy = true; state.error = '';
      box.querySelector('[data-create]').disabled = true;
      try {
        state.made = await assist(M.linksPath(a.id), { method: 'POST', body: M.createBody(req) });
        await reload(false);
      } catch (err) { state.error = t(M.errorKey(err.code)); }
      state.busy = false;
      draw();
    }

    async function reload(redraw = true) {
      try { state.links = (await assist(M.linksPath(a.id))).links || []; } catch { state.links = []; }
      if (redraw) draw();
    }

    config().then(() => reload());
    draw();
  }

  return { config, open };
}
